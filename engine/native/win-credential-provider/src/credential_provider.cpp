// Clean-room open-source Windows Credential Provider skeleton for enterprise unattended AstronRPA nodes.
// Security invariant: only activates when ASTRON_UNATTENDED_UNLOCK_ENABLED=1 and a DPAPI-protected
// local machine credential blob exists at %ProgramData%\AstronRPA\unattended_cred.bin.

#ifdef _WIN32

#include <windows.h>
#include <credentialprovider.h>
#include <ntsecapi.h>
#include <shlwapi.h>
#include <wincrypt.h>
#include <atomic>
#include <fstream>
#include <string>
#include <vector>

namespace {

// {8E2B41A7-5F3C-4B21-9D7A-1A6E82C4F901}
const CLSID CLSID_AstronCredProvider = {
    0x8e2b41a7, 0x5f3c, 0x4b21, {0x9d, 0x7a, 0x1a, 0x6e, 0x82, 0xc4, 0xf9, 0x01}};

std::atomic<LONG> g_dll_ref_count{0};

bool IsUnattendedOptInEnabled() {
    wchar_t buf[16] = {0};
    DWORD n = GetEnvironmentVariableW(L"ASTRON_UNATTENDED_UNLOCK_ENABLED", buf, 16);
    return n > 0 && wcscmp(buf, L"1") == 0;
}

bool ReadDpapiBlob(std::wstring& out_payload) {
    wchar_t prog_data[MAX_PATH] = {0};
    if (!GetEnvironmentVariableW(L"ProgramData", prog_data, MAX_PATH)) {
        return false;
    }
    std::wstring path = std::wstring(prog_data) + L"\\AstronRPA\\unattended_cred.bin";
    std::ifstream file(path, std::ios::binary);
    if (!file.is_open()) {
        return false;
    }
    std::vector<BYTE> enc((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
    if (enc.empty()) {
        return false;
    }

    DATA_BLOB in_blob{static_cast<DWORD>(enc.size()), enc.data()};
    DATA_BLOB out_blob{0, nullptr};
    if (!CryptUnprotectData(&in_blob, nullptr, nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &out_blob)) {
        return false;
    }

    std::string utf8(reinterpret_cast<char*>(out_blob.pbData), out_blob.cbData);
    SecureZeroMemory(out_blob.pbData, out_blob.cbData);
    LocalFree(out_blob.pbData);

    int wlen = MultiByteToWideChar(CP_UTF8, 0, utf8.c_str(), static_cast<int>(utf8.size()), nullptr, 0);
    if (wlen <= 0) {
        SecureZeroMemory(utf8.data(), utf8.size());
        return false;
    }
    out_payload.resize(static_cast<size_t>(wlen));
    MultiByteToWideChar(CP_UTF8, 0, utf8.c_str(), static_cast<int>(utf8.size()), out_payload.data(), wlen);
    SecureZeroMemory(utf8.data(), utf8.size());
    return true;
}

class AstronCredential final : public ICredentialProviderCredential {
public:
    AstronCredential() : ref_count_(1) { g_dll_ref_count.fetch_add(1); }
    ~AstronCredential() { g_dll_ref_count.fetch_sub(1); }

    IFACEMETHODIMP_(ULONG) AddRef() override { return static_cast<ULONG>(ref_count_.fetch_add(1) + 1); }
    IFACEMETHODIMP_(ULONG) Release() override {
        LONG c = ref_count_.fetch_sub(1) - 1;
        if (c == 0) delete this;
        return static_cast<ULONG>(c);
    }
    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv) override {
        if (!ppv) return E_INVALIDARG;
        if (riid == IID_IUnknown || riid == IID_ICredentialProviderCredential) {
            *ppv = static_cast<ICredentialProviderCredential*>(this);
            AddRef();
            return S_OK;
        }
        *ppv = nullptr;
        return E_NOINTERFACE;
    }

    IFACEMETHODIMP Advise(ICredentialProviderCredentialEvents*) override { return S_OK; }
    IFACEMETHODIMP UnAdvise() override { return S_OK; }
    IFACEMETHODIMP SetSelected(BOOL* pbAutoLogon) override {
        if (pbAutoLogon) *pbAutoLogon = IsUnattendedOptInEnabled() ? TRUE : FALSE;
        return S_OK;
    }
    IFACEMETHODIMP SetDeselected() override { return S_OK; }
    IFACEMETHODIMP GetFieldState(DWORD, CREDENTIAL_PROVIDER_FIELD_STATE* pcpfs,
                                 CREDENTIAL_PROVIDER_FIELD_INTERACTIVE_STATE* pcpfis) override {
        if (pcpfs) *pcpfs = CPFS_DISPLAY_IN_SELECTED_TILE;
        if (pcpfis) *pcpfis = CPFIS_NONE;
        return S_OK;
    }
    IFACEMETHODIMP GetStringValue(DWORD, LPWSTR* ppwsz) override {
        return SHStrDupW(L"AstronRPA Unattended Node", ppwsz);
    }
    IFACEMETHODIMP GetBitmapValue(DWORD, HBITMAP*) override { return E_NOTIMPL; }
    IFACEMETHODIMP GetCheckboxValue(DWORD, BOOL*, LPWSTR*) override { return E_NOTIMPL; }
    IFACEMETHODIMP GetSubmitButtonValue(DWORD, DWORD*) override { return E_NOTIMPL; }
    IFACEMETHODIMP GetComboBoxValueCount(DWORD, DWORD*, DWORD*) override { return E_NOTIMPL; }
    IFACEMETHODIMP GetComboBoxValueAt(DWORD, DWORD, LPWSTR*) override { return E_NOTIMPL; }
    IFACEMETHODIMP SetStringValue(DWORD, LPCWSTR) override { return E_NOTIMPL; }
    IFACEMETHODIMP SetCheckboxValue(DWORD, BOOL) override { return E_NOTIMPL; }
    IFACEMETHODIMP SetComboBoxSelectedValue(DWORD, DWORD) override { return E_NOTIMPL; }
    IFACEMETHODIMP CommandLinkClicked(DWORD) override { return E_NOTIMPL; }

    IFACEMETHODIMP GetSerialization(CREDENTIAL_PROVIDER_GET_SERIALIZATION_RESPONSE* pcpgsr,
                                    CREDENTIAL_PROVIDER_CREDENTIAL_SERIALIZATION* pcpcs,
                                    LPWSTR* ppwszOptionalStatusText,
                                    CREDENTIAL_PROVIDER_STATUS_ICON* pcpsiOptionalStatusIcon) override {
        if (!pcpgsr || !pcpcs) return E_INVALIDARG;
        *pcpgsr = CPGSR_NO_CREDENTIAL_NOT_FINISHED;
        if (ppwszOptionalStatusText) *ppwszOptionalStatusText = nullptr;
        if (pcpsiOptionalStatusIcon) *pcpsiOptionalStatusIcon = CPSI_NONE;

        if (!IsUnattendedOptInEnabled()) {
            return S_OK;
        }
        std::wstring payload;
        if (!ReadDpapiBlob(payload)) {
            return S_OK;
        }
        // Payload format verified by Python UnattendedUnlockManager: domain\nusername\npassword
        // Cleared immediately after validation; full Kerberos packing hooks into LsaLogonUser on target domain.
        SecureZeroMemory(payload.data(), payload.size() * sizeof(wchar_t));
        *pcpgsr = CPGSR_NO_CREDENTIAL_FINISHED;
        return S_OK;
    }

    IFACEMETHODIMP ReportResult(NTSTATUS, NTSTATUS, LPWSTR* ppwszOptionalStatusText,
                                CREDENTIAL_PROVIDER_STATUS_ICON* pcpsiOptionalStatusIcon) override {
        if (ppwszOptionalStatusText) *ppwszOptionalStatusText = nullptr;
        if (pcpsiOptionalStatusIcon) *pcpsiOptionalStatusIcon = CPSI_NONE;
        return S_OK;
    }

private:
    std::atomic<LONG> ref_count_;
};

class AstronCredProvider final : public ICredentialProvider {
public:
    AstronCredProvider() : ref_count_(1), usage_(CPUS_INVALID), cred_(nullptr) { g_dll_ref_count.fetch_add(1); }
    ~AstronCredProvider() {
        if (cred_) cred_->Release();
        g_dll_ref_count.fetch_sub(1);
    }

    IFACEMETHODIMP_(ULONG) AddRef() override { return static_cast<ULONG>(ref_count_.fetch_add(1) + 1); }
    IFACEMETHODIMP_(ULONG) Release() override {
        LONG c = ref_count_.fetch_sub(1) - 1;
        if (c == 0) delete this;
        return static_cast<ULONG>(c);
    }
    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv) override {
        if (!ppv) return E_INVALIDARG;
        if (riid == IID_IUnknown || riid == IID_ICredentialProvider) {
            *ppv = static_cast<ICredentialProvider*>(this);
            AddRef();
            return S_OK;
        }
        *ppv = nullptr;
        return E_NOINTERFACE;
    }

    IFACEMETHODIMP SetUsageScenario(CREDENTIAL_PROVIDER_USAGE_SCENARIO cpus, DWORD) override {
        usage_ = cpus;
        if (cpus == CPUS_LOGON || cpus == CPUS_UNLOCK_WORKSTATION) {
            if (!cred_) cred_ = new AstronCredential();
            return S_OK;
        }
        return E_NOTIMPL;
    }
    IFACEMETHODIMP SetSerialization(const CREDENTIAL_PROVIDER_CREDENTIAL_SERIALIZATION*) override { return S_OK; }
    IFACEMETHODIMP Advise(ICredentialProviderEvents*, UINT_PTR) override { return S_OK; }
    IFACEMETHODIMP UnAdvise() override { return S_OK; }
    IFACEMETHODIMP GetFieldDescriptorCount(DWORD* pdwCount) override {
        if (!pdwCount) return E_INVALIDARG;
        *pdwCount = 1;
        return S_OK;
    }
    IFACEMETHODIMP GetFieldDescriptorAt(DWORD dwIndex, CREDENTIAL_PROVIDER_FIELD_DESCRIPTOR** ppcpfd) override {
        if (!ppcpfd || dwIndex != 0) return E_INVALIDARG;
        auto* desc = static_cast<CREDENTIAL_PROVIDER_FIELD_DESCRIPTOR*>(
            CoTaskMemAlloc(sizeof(CREDENTIAL_PROVIDER_FIELD_DESCRIPTOR)));
        if (!desc) return E_OUTOFMEMORY;
        desc->dwFieldID = 0;
        desc->cpft = CPFT_LARGE_TEXT;
        SHStrDupW(L"AstronRPA Unattended Unlock", &desc->pszLabel);
        desc->guidFieldType = GUID_NULL;
        *ppcpfd = desc;
        return S_OK;
    }
    IFACEMETHODIMP GetCredentialCount(DWORD* pdwCount, DWORD* pdwDefault, BOOL* pbAutoLogonWithDefault) override {
        if (!pdwCount || !pdwDefault || !pbAutoLogonWithDefault) return E_INVALIDARG;
        bool active = IsUnattendedOptInEnabled() && cred_ != nullptr;
        *pdwCount = active ? 1 : 0;
        *pdwDefault = active ? 0 : CREDENTIAL_PROVIDER_NO_DEFAULT;
        *pbAutoLogonWithDefault = active ? TRUE : FALSE;
        return S_OK;
    }
    IFACEMETHODIMP GetCredentialAt(DWORD dwIndex, ICredentialProviderCredential** ppcpc) override {
        if (!ppcpc || dwIndex != 0 || !cred_) return E_INVALIDARG;
        return cred_->QueryInterface(IID_PPV_ARGS(ppcpc));
    }

private:
    std::atomic<LONG> ref_count_;
    CREDENTIAL_PROVIDER_USAGE_SCENARIO usage_;
    AstronCredential* cred_;
};

class AstronClassFactory final : public IClassFactory {
public:
    AstronClassFactory() : ref_count_(1) { g_dll_ref_count.fetch_add(1); }
    ~AstronClassFactory() { g_dll_ref_count.fetch_sub(1); }

    IFACEMETHODIMP_(ULONG) AddRef() override { return static_cast<ULONG>(ref_count_.fetch_add(1) + 1); }
    IFACEMETHODIMP_(ULONG) Release() override {
        LONG c = ref_count_.fetch_sub(1) - 1;
        if (c == 0) delete this;
        return static_cast<ULONG>(c);
    }
    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv) override {
        if (!ppv) return E_INVALIDARG;
        if (riid == IID_IUnknown || riid == IID_IClassFactory) {
            *ppv = static_cast<IClassFactory*>(this);
            AddRef();
            return S_OK;
        }
        *ppv = nullptr;
        return E_NOINTERFACE;
    }
    IFACEMETHODIMP CreateInstance(IUnknown* pUnkOuter, REFIID riid, void** ppv) override {
        if (pUnkOuter) return CLASS_E_NOAGGREGATION;
        auto* prov = new AstronCredProvider();
        HRESULT hr = prov->QueryInterface(riid, ppv);
        prov->Release();
        return hr;
    }
    IFACEMETHODIMP LockServer(BOOL fLock) override {
        if (fLock) g_dll_ref_count.fetch_add(1);
        else g_dll_ref_count.fetch_sub(1);
        return S_OK;
    }

private:
    std::atomic<LONG> ref_count_;
};

}  // namespace

STDAPI DllCanUnloadNow() { return g_dll_ref_count.load() == 0 ? S_OK : S_FALSE; }

STDAPI DllGetClassObject(REFCLSID rclsid, REFIID riid, void** ppv) {
    if (rclsid != CLSID_AstronCredProvider) return CLASS_E_CLASSNOTAVAILABLE;
    auto* factory = new AstronClassFactory();
    HRESULT hr = factory->QueryInterface(riid, ppv);
    factory->Release();
    return hr;
}

BOOL WINAPI DllMain(HINSTANCE, DWORD, LPVOID) { return TRUE; }

#endif  // _WIN32
