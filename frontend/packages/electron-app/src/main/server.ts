import { exec, execFile, spawn } from 'node:child_process'
import fsSync from 'node:fs'
import fs from 'node:fs/promises'
import { join } from 'node:path'
import { to } from 'await-to-js'

import { toUnicode } from '../common'

import { getSkippedEngineRoutePort, isEngineStartSkipped } from './config'
import { isDevEngineReady } from './devEngineHealth'
import { mainToRender } from './event'
import { extract7z } from './file'
import logger from './log'
import { appWorkPath, confPath, pythonExe, resourcePath } from './path'
import { getMainWindow } from './window'
import { envJson } from './env'

process.on('uncaughtException', (err) => {
  logger.error(`uncaughtException: ${err.message}`)
})

function sendToRender(message: string, percent: number) {
  const unicodeMessage = `{"type":"sync","msg":{"msg":"${toUnicode(message)}","step":${percent}}}`
  mainToRender('scheduler-event', unicodeMessage, undefined, true)
}

function sendReady(routePort: number) {
  const message = JSON.stringify({
    type: 'sync_cancel',
    msg: { route_port: routePort, step: 100 },
  })
  mainToRender('scheduler-event', message, undefined, true)
}

/**
 * 检查 python envJson.SCHEDULER_NAME 是否正在运行
 */
export function checkPythonRpaProcess() {
  return new Promise<boolean>((resolve) => {
    if (process.platform !== 'win32') {
      execFile('ps', ['-eo', 'args'], (error, stdout) => {
        if (error) {
          return resolve(false)
        }
        const isRunning = stdout
          .split(/\r?\n/)
          .some(line => line.includes(envJson.SCHEDULER_NAME) && !line.includes('ps -eo args'))
        resolve(isRunning)
      })
    }
    else {
      // Query actual Win32_Process CommandLine instead of `tasklist /v` (which only outputs window titles)
      const psScript = `Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ForEach-Object { $_.CommandLine }`
      execFile(
        'powershell.exe',
        ['-NoProfile', '-NonInteractive', '-Command', psScript],
        { windowsHide: true, timeout: 8000 },
        (error, stdout) => {
          if (error) {
            logger.warn(`Win32_Process check failed: ${error.message}`)
            return resolve(false)
          }
          const isRunning = stdout.includes(envJson.SCHEDULER_NAME)
          resolve(isRunning)
        },
      )
    }
  })
}

/**
 * 启动服务
 */
export async function startServer() {
  // 查看是否已经启动 envJson.SCHEDULER_NAME
  if (isEngineStartSkipped()) {
    const port = getSkippedEngineRoutePort()
    logger.info(`Skipping bundled Engine start, checking external Engine at 127.0.0.1:${port}`)
    setTimeout(async () => {
      const ready = await isDevEngineReady(port)
      if (!ready) {
        logger.error(`External Engine is not ready at http://127.0.0.1:${port}/rpa-local-route/health`)
        return
      }
      sendReady(port)
    }, 1000)
    return
  }

  const isRunning = await checkPythonRpaProcess()
  if (isRunning) {
    logger.info(`${envJson.SCHEDULER_NAME} is running`)
    return
  }

  logger.info('正在启动服务')
  sendToRender('正在启动服务', 90)

  const childEnv: NodeJS.ProcessEnv = {
    ...process.env,
    ASTRON_RESOURCE_DIR: resourcePath,
    ASTRON_APP_WORK_PATH: appWorkPath,
  }
  const hostExePath = join(resourcePath, 'astron_flow_host.exe')
  if (fsSync.existsSync(hostExePath)) {
    childEnv.ASTRON_FLOW_HOST_EXE = hostExePath
  }
  const builtinBrowserExe = join(resourcePath, 'builtin_browser', process.platform === 'win32' ? 'chrome.exe' : 'chrome')
  if (fsSync.existsSync(builtinBrowserExe)) {
    childEnv.ASTRON_BUILTIN_BROWSER_EXE = builtinBrowserExe
  }
  const pipHostExe = join(resourcePath, 'astron_pip_host.exe')
  if (fsSync.existsSync(pipHostExe)) {
    childEnv.ASTRON_PIP_HOST_EXE = pipHostExe
  }

  const rpaSetup = spawn(
    pythonExe,
    ['-m', envJson.SCHEDULER_NAME, `--conf=${confPath}`],
    { cwd: appWorkPath, env: childEnv }
  )

  rpaSetup.stdout?.on('data', (data) => msgFilter(data.toString()))

  rpaSetup.stderr?.on('data', (data) => {
    logger.info(`${envJson.SCHEDULER_NAME} stderr: ${data.toString()}`)
  })

  rpaSetup.on('close', (code) => {
    if (code === 0) {
      logger.info(`${envJson.SCHEDULER_NAME} exited successfully.`)
    }
    else {
      logger.error(`${envJson.SCHEDULER_NAME} exited with error code: ${code}`)
    }
  })

  rpaSetup.on('error', (error) => {
    logger.error(`Failed to start ${envJson.SCHEDULER_NAME}: ${error.message}`)
  })
}

/**
 * 关闭所有子进程
 */
export function closeSubProcess() {
  if (isEngineStartSkipped()) {
    logger.info('Skipping Engine cleanup because Engine start is disabled')
    return Promise.resolve()
  }

  return new Promise<void>((resolve) => {
    exec(
      `"${pythonExe}" -m ${envJson.SCHEDULER_NAME} --stop="True"`,
      { cwd: appWorkPath },
      (error) => {
        if (error) {
          logger.error(`${envJson.SCHEDULER_NAME} closeSubProcess error: ${error}`)
        } else {
          logger.info(`${envJson.SCHEDULER_NAME} closeSubProcess success`)
        }
        resolve()
      }
    )
  })
}

/**
 * 消息过滤器，处理从Python进程接收到的消息
 * @param msg - 从Python进程输出的原始消息字符串
 */
function msgFilter(msg: string) {
  const win = getMainWindow()
  // 匹配以 ||emit|| 开头的字符串
  const match = msg.match(/\|\|emit\|\|(.*)/)
  if (match && win) {
    // 发送到渲染进程
    const message = match[1].trim().replaceAll('"', '')
    logger.info(`${envJson.SCHEDULER_NAME} message: `, message)
    win.webContents.send('scheduler-event', message)
  }
}

/**
 * 检查资源目录中需要解压的Python包
 * @returns 需要解压的压缩包文件名数组
 */
async function checkNeedExtractPythonPackage() {
  if (process.platform === 'win32') {
    const fileNames = await fs.readdir(resourcePath)
    return fileNames.filter(fileName => fileName.endsWith('.7z'))
  }
  logger.info('No python package in resources for non-windows platform')
  return []
}

/**
 * 读取哈希文件内容
 * @param hashFilePath - 哈希文件路径（通常以.sha256.txt结尾）
 * @returns 哈希文件中的哈希值字符串
 */
async function readHashFile(hashFilePath: string): Promise<string> {
  try {
    const hashContent = await fs.readFile(hashFilePath, 'utf-8')
    return hashContent.trim()
  } catch (error) {
    logger.error(`读取hash文件失败: ${hashFilePath}`, error)
    throw error
  }
}

/**
 * 检查单个文件是否需要重新解压
 * @param packageFile - 压缩包文件名
 * @returns 是否需要重新解压
 * */
async function checkSingleFile(packageFile: string): Promise<boolean> {
  const archiveName = packageFile.replace('.7z', '')
  const archivePath = join(appWorkPath, archiveName)
  const hashFileName = `${packageFile}.sha256.txt`
  const resourceHashPath = join(resourcePath, hashFileName)
  const appWorkHashPath = join(appWorkPath, hashFileName)

  logger.info(`检查文件: ${packageFile}`)

  try {
    // 1. 检查资源目录中的hash文件是否存在
    await fs.access(resourceHashPath)

    // 2. 并行检查解压文件和用户数据目录中的hash文件是否存在
    const [archiveExists, hashFileExists] = await Promise.all([
      fs.access(archivePath).then(() => true).catch(() => false),
      fs.access(appWorkHashPath).then(() => true).catch(() => false)
    ])

    // 3. 如果解压文件不存在，需要重新解压
    if (!archiveExists) {
      logger.warn(`解压文件不存在: ${packageFile}`)
      return true
    }

    // 4. 如果用户数据目录中的hash文件不存在，需要重新解压
    if (!hashFileExists) {
      logger.warn(`用户数据目录hash文件不存在: ${packageFile}`)
      return true
    }

    // 5. 并行读取两个hash文件的内容
    const [resourceHash, appWorkHash] = await Promise.all([
      readHashFile(resourceHashPath),
      readHashFile(appWorkHashPath)
    ])

    // 6. 如果任何一个hash文件内容为空，需要重新解压
    if (!resourceHash || !appWorkHash) {
      logger.warn(`hash文件内容为空: ${packageFile}`)
      return true
    }

    // 7. 比较hash值，如果不匹配则需要重新解压
    if (resourceHash !== appWorkHash) {
      logger.warn(`hash不匹配: ${packageFile}`)
      return true
    } else {
      logger.info(`hash验证通过: ${packageFile}`)
    }

    return false
  } catch (error) {
    logger.error(`检查解压文件失败: ${packageFile}`, error)
    return true
  }
}

/**
 * 检查并清理已解压的文件，根据哈希验证结果确定需要重新解压的文件列表
 * @param packageFiles - 需要检查的压缩包文件名数组
 * @returns 需要重新解压的文件名数组
 */
async function checkAndCleanExtractedFiles(packageFiles: string[]): Promise<string[]> {
  const needExtractFiles: string[] = []

  for (const packageFile of packageFiles) {
    const needExtract = await checkSingleFile(packageFile)
    if (needExtract) {
      needExtractFiles.push(packageFile)
    }
  }

  logger.info(`需要重新解压的文件数量: ${needExtractFiles.length}`)
  return needExtractFiles
}

/**
 * 复制单个文件
 * @param fileName - 文件名
 * @returns 复制结果
 */
async function copySingleFile(fileName: string): Promise<boolean> {
  const sourcePath = join(resourcePath, fileName)
  const targetPath = join(appWorkPath, fileName)

  try {
    // 检查源文件是否存在
    await fs.access(sourcePath)
    logger.info(`复制文件: ${fileName}`)
    await fs.copyFile(sourcePath, targetPath)
    return true
  } catch (error) {
    logger.error(`复制文件失败: ${fileName}`, error)
    throw error
  }
}

/**
 * 确保用户数据目录存在
 */
async function ensureAppWorkPathExists(): Promise<void> {
  try {
    await fs.access(appWorkPath)
  } catch {
    logger.info(`创建用户数据目录: ${appWorkPath}`)
    await fs.mkdir(appWorkPath, { recursive: true })
  }
}

/**
 * 启动后端服务的主入口函数
 */
export async function startBackend() {
  if (globalThis.serverRunning)
    return

  sendToRender('正在初始化', 10)

  if (isEngineStartSkipped()) {
    startServer()
    return
  }

  // 检查 python envJson.SCHEDULER_NAME 是否正在运行
  const isRunning = await checkPythonRpaProcess()
  if (isRunning) {
    logger.info('rpa is already running')
    return
  }

  // 安装资源目录下的需要解压的 python 包
  const packageFiles = await checkNeedExtractPythonPackage()

  // 如果没有需要处理的包，直接启动服务
  if (packageFiles.length === 0) {
    logger.info('没有需要处理的python包')
    startServer()
    return
  }

  logger.info(`发现需要处理的python包: ${packageFiles.join(', ')}`)

  // 检查是否有需要解压的 python 包（比对 packageFiles 与 appWorkPath 下的文件 hash 是否一致）
  const needExtractFiles = await checkAndCleanExtractedFiles(packageFiles)

  // 如果没有需要解压的文件，直接启动服务
  if (needExtractFiles.length === 0) {
    logger.info('所有python包都已正确解压，无需重新解压')
    startServer()
    return
  }

  await ensureAppWorkPathExists()

  logger.info(`需要解压的文件: ${needExtractFiles.join(', ')}`)

  let preStep = 30;
  const singlePercentStep = (90 - preStep) / needExtractFiles.length;
  sendToRender('正在解压Python包', preStep)

  // 解压所有文件
  await Promise.allSettled(needExtractFiles.map(file => extractAndCleanFile(file, (percent) => {
    const newStep = preStep + (percent / 100 * singlePercentStep);
    sendToRender('解压中...', newStep)
  })))

  startServer()
}

/**
 * 原子解压单个文件：先解压并校验临时目录，再安全替换目标目录，避免解压中断毁掉旧环境
 * @param fileName - 需要解压的文件名
 */
async function extractAndCleanFile(fileName: string, percentCallback: (percent: number) => void): Promise<void> {
  const archivePath = join(resourcePath, fileName)
  const outputDir = join(appWorkPath, fileName.replace('.7z', ''))
  const tempOutputDir = `${outputDir}.temp`
  const backupOutputDir = `${outputDir}.bak`

  // 1. 仅清理残留的临时/备份目录，保留现有正常环境直到新解压完成
  const [cleanErr] = await to(Promise.all([
    fs.rm(tempOutputDir, { recursive: true, force: true }),
    fs.rm(backupOutputDir, { recursive: true, force: true }),
  ]))
  if (cleanErr) {
    logger.error(`清理临时目录失败: ${cleanErr}`)
    return
  }

  // 2. 先完整解压到临时目录
  logger.info(`开始原子解压到临时目录: ${tempOutputDir}`)
  const [extractErr] = await to(extract7z(archivePath, tempOutputDir, percentCallback))
  if (extractErr) {
    logger.error(`解压 ${fileName} 失败，保留原有环境: ${extractErr}`)
    await to(fs.rm(tempOutputDir, { recursive: true, force: true }))
    return
  }

  // 3. 校验关键入口文件完整性（python_core 必须包含 python.exe）
  if (fileName === 'python_core.7z' && process.platform === 'win32') {
    const extractedPythonExe = join(tempOutputDir, 'python.exe')
    const hasPythonExe = await fs.access(extractedPythonExe).then(() => true).catch(() => false)
    if (!hasPythonExe) {
      logger.error(`解压产物校验失败，未找到 ${extractedPythonExe}，回滚本次解压`)
      await to(fs.rm(tempOutputDir, { recursive: true, force: true }))
      return
    }
  }

  // 4. 原子切换：旧目录 -> .bak，新目录 -> 目标目录；失败自动回滚
  const hasExisting = await fs.access(outputDir).then(() => true).catch(() => false)
  if (hasExisting) {
    const [bakErr] = await to(fs.rename(outputDir, backupOutputDir))
    if (bakErr) {
      logger.error(`现有目录被占用，无法切换 ${outputDir}: ${bakErr}`)
      await to(fs.rm(tempOutputDir, { recursive: true, force: true }))
      return
    }
  }

  const [swapErr] = await to(fs.rename(tempOutputDir, outputDir))
  if (swapErr) {
    logger.error(`切换到新目录失败，正在恢复备份 ${outputDir}: ${swapErr}`)
    if (hasExisting) {
      await to(fs.rename(backupOutputDir, outputDir))
    }
    await to(fs.rm(tempOutputDir, { recursive: true, force: true }))
    return
  }

  // 5. 复制 hash 文件并清理备份目录
  await copySingleFile(`${fileName}.sha256.txt`)
  if (hasExisting) {
    await to(fs.rm(backupOutputDir, { recursive: true, force: true }))
  }
}
