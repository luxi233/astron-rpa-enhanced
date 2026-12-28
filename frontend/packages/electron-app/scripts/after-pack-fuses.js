/**
 * Zero-dependency Electron V1 Fuse hardening hook for electron-builder `afterPack`.
 *
 * Patches the official Electron fuse wire inside the packaged binary:
 *   [0] RunAsNode                             -> '0' (disabled: blocks ELECTRON_RUN_AS_NODE=1 abuse)
 *   [2] EnableNodeOptionsEnvironmentVariable  -> '0' (disabled: blocks NODE_OPTIONS injection)
 *   [3] EnableNodeCliInspectArguments         -> '0' (disabled: blocks --inspect remote debugging)
 *   [5] OnlyLoadAppFromAsar                   -> '1' (enabled: enforces loading from app.asar)
 *
 * Note: [4] EnableEmbeddedAsarIntegrityValidation is intentionally left unchanged because
 * enabling it without injecting a matching PE/Mach-O ElectronAsar integrity header prevents startup.
 */

const fs = require('node:fs')
const path = require('node:path')

const FUSE_SENTINEL = Buffer.from('dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX', 'ascii')
const FUSE_VERSION_V1 = 1

const FUSE_INDEX = {
  RunAsNode: 0,
  EnableCookieEncryption: 1,
  EnableNodeOptionsEnvironmentVariable: 2,
  EnableNodeCliInspectArguments: 3,
  EnableEmbeddedAsarIntegrityValidation: 4,
  OnlyLoadAppFromAsar: 5,
}

const TARGET_FUSES = {
  [FUSE_INDEX.RunAsNode]: '0',
  [FUSE_INDEX.EnableNodeOptionsEnvironmentVariable]: '0',
  [FUSE_INDEX.EnableNodeCliInspectArguments]: '0',
  [FUSE_INDEX.OnlyLoadAppFromAsar]: '1',
}

function patchElectronFuses(binaryPath, overrides = TARGET_FUSES) {
  if (!fs.existsSync(binaryPath)) {
    throw new Error(`Electron binary not found for fuse patching: ${binaryPath}`)
  }

  const buf = fs.readFileSync(binaryPath)
  const sentinelOffset = buf.indexOf(FUSE_SENTINEL)
  if (sentinelOffset === -1) {
    throw new Error(`Electron fuse sentinel not found in ${binaryPath}`)
  }

  const versionOffset = sentinelOffset + FUSE_SENTINEL.length
  const lengthOffset = versionOffset + 1
  const wireOffset = lengthOffset + 1

  const fuseVersion = buf[versionOffset]
  const fuseLength = buf[lengthOffset]
  if (fuseVersion !== FUSE_VERSION_V1 || fuseLength < 6) {
    throw new Error(`Unsupported Electron fuse wire (version=${fuseVersion}, length=${fuseLength})`)
  }

  const before = buf.subarray(wireOffset, wireOffset + fuseLength).toString('ascii')
  for (const [idxStr, desiredChar] of Object.entries(overrides)) {
    const idx = Number(idxStr)
    if (idx >= 0 && idx < fuseLength) {
      buf[wireOffset + idx] = desiredChar.charCodeAt(0)
    }
  }
  const after = buf.subarray(wireOffset, wireOffset + fuseLength).toString('ascii')

  fs.writeFileSync(binaryPath, buf)
  return { binaryPath, fuseVersion, fuseLength, before, after }
}

function resolveExecutablePath(context) {
  const { appOutDir, electronPlatformName, packager } = context
  const productFilename = packager.appInfo.productFilename
  if (electronPlatformName === 'win32') {
    return path.join(appOutDir, `${productFilename}.exe`)
  }
  if (electronPlatformName === 'darwin') {
    return path.join(appOutDir, `${productFilename}.app`, 'Contents', 'MacOS', productFilename)
  }
  const executableName = packager.executableName || productFilename
  return path.join(appOutDir, executableName)
}

async function afterPack(context) {
  const binaryPath = resolveExecutablePath(context)
  const result = patchElectronFuses(binaryPath)
  console.log(
    `[afterPack] Hardened Electron fuses on ${path.basename(result.binaryPath)}: `
    + `${result.before} -> ${result.after}`,
  )
  return result
}

afterPack.patchElectronFuses = patchElectronFuses
afterPack.FUSE_SENTINEL = FUSE_SENTINEL
afterPack.FUSE_INDEX = FUSE_INDEX
afterPack.TARGET_FUSES = TARGET_FUSES

module.exports = afterPack
