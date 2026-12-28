// Only local loopback origins are static defaults; remote origins are derived dynamically from conf.yaml remote_addr.
const REQUEST_WHITE_URL = [
  'http://127.0.0.1:1420/*',
  'http://127.0.0.1:8003/*',
  'http://127.0.0.1:8006/*',
]

export const envJson = {
  REQUEST_WHITE_URL,
  SCHEDULER_NAME: 'astronverse.scheduler',
}
