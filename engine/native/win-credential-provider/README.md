# AstronRPA Enterprise Windows Credential Provider (Unattended Unlock)

Clean-room open-source Win32 COM `ICredentialProvider` skeleton for enterprise unattended RPA robot nodes.

## Security Guardrails
- **Explicit opt-in only**: remains inactive unless `ASTRON_UNATTENDED_UNLOCK_ENABLED=1` is set by IT/GPO.
- **No plaintext secrets on disk**: credentials are sealed via DPAPI (`CryptProtectData` / `unattended_unlock.py`) and decrypted in memory only during `GetSerialization`, then immediately wiped via `SecureZeroMemory`.
- **Audit trail**: every arm/revoke event is logged to `unattended_audit.jsonl`.

## Build (Windows MSVC x64)
```powershell
cmake -B build -G "Visual Studio 17 2022" -A x64
cmake --build build --config Release
```
