// Clean-room Windows Child Session Picture-in-Picture (PiP) host for AstronRPA.
//
// Features:
// 1. Enables Windows Child Sessions via WTSEnableChildSessions(TRUE).
// 2. Embeds an ActiveX MsTscAx RDP client inside a resizable Win32 PiP window
//    and enables ConnectToChildSession via IMsRdpExtendedSettings::put_Property
//    (IID {302D8188-0052-4807-806A-362B628F9AC5}) with IDispatch fallback.
// 3. Launches virtual_engine.py inside the isolated Child Session via
//    WTSQueryUserToken (or elevated DuplicateTokenEx + TokenSessionId fallback)
//    and CreateProcessAsUserW on winsta0\default.
// 4. Supports --auto-close-after to automatically close the PiP window when the
//    child-session worker exits, plus a loopback Named Pipe control channel
//    (\\.\pipe\AstronRpaPipHost_<port>).
//
// Build on Windows 10/11 Pro/Enterprise with MSVC + ATL + CMake:
//   cmake -B build && cmake --build build --config Release

#ifdef _WIN32

#include <windows.h>
#include <shellapi.h>
#include <wtsapi32.h>
#include <userenv.h>
#include <ole2.h>
#include <oaidl.h>
#include <atlbase.h>
#include <atlwin.h>
#include <atomic>
#include <string>
#include <thread>
#include <vector>

namespace {

// Standard Microsoft RDP ActiveX IMsRdpExtendedSettings COM interface
// IID: {302D8188-0052-4807-806A-362B628F9AC5}
MIDL_INTERFACE("302D8188-0052-4807-806A-362B628F9AC5")
IMsRdpExtendedSettingsCompat : public IUnknown {
public:
    virtual HRESULT STDMETHODCALLTYPE put_Property(BSTR bstrPropertyName, VARIANT* pValue) = 0;
    virtual HRESULT STDMETHODCALLTYPE get_Property(BSTR bstrPropertyName, VARIANT* pValue) = 0;
};

constexpr wchar_t kPipWindowClass[] = L"AstronRpaPipHostWindow";
constexpr wchar_t kPipWindowTitle[] = L"AstronRPA 画中画虚拟桌面 (Child Session)";

struct HostArgs {
    std::wstring enginePath;
    std::wstring pythonPath;
    int port = 13199;
    int width = 1280;
    int height = 720;
    bool autoCloseAfter = false;
};

HostArgs ParseCommandLine() {
    HostArgs args;
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv) {
        return args;
    }
    for (int i = 1; i < argc; ++i) {
        std::wstring token(argv[i]);
        if (token.rfind(L"--python-path=", 0) == 0) {
            args.pythonPath = token.substr(14);
        } else if (token.rfind(L"--port=", 0) == 0) {
            args.port = _wtoi(token.substr(7).c_str());
        } else if (token.rfind(L"--width=", 0) == 0) {
            args.width = _wtoi(token.substr(8).c_str());
        } else if (token.rfind(L"--height=", 0) == 0) {
            args.height = _wtoi(token.substr(9).c_str());
        } else if (token == L"--auto-close-after") {
            args.autoCloseAfter = true;
        } else if (args.enginePath.empty()) {
            args.enginePath = token;
        }
    }
    LocalFree(argv);
    return args;
}

bool SetDispatchProperty(IDispatch* disp, LPCOLESTR name, VARIANT* value) {
    if (!disp) return false;
    DISPID dispid = DISPID_UNKNOWN;
    LPOLESTR names[1] = {const_cast<LPOLESTR>(name)};
    if (FAILED(disp->GetIDsOfNames(IID_NULL, names, 1, LOCALE_USER_DEFAULT, &dispid))) {
        return false;
    }
    DISPID putId = DISPID_PROPERTYPUT;
    DISPPARAMS params{};
    params.rgvarg = value;
    params.rgdispidNamedArgs = &putId;
    params.cArgs = 1;
    params.cNamedArgs = 1;
    return SUCCEEDED(disp->Invoke(
        dispid, IID_NULL, LOCALE_USER_DEFAULT, DISPATCH_PROPERTYPUT, &params, nullptr, nullptr, nullptr));
}

bool InvokeZeroArgMethod(IDispatch* disp, LPCOLESTR name) {
    if (!disp) return false;
    DISPID dispid = DISPID_UNKNOWN;
    LPOLESTR names[1] = {const_cast<LPOLESTR>(name)};
    if (FAILED(disp->GetIDsOfNames(IID_NULL, names, 1, LOCALE_USER_DEFAULT, &dispid))) {
        return false;
    }
    DISPPARAMS params{};
    return SUCCEEDED(
        disp->Invoke(dispid, IID_NULL, LOCALE_USER_DEFAULT, DISPATCH_METHOD, &params, nullptr, nullptr, nullptr));
}

HANDLE ObtainChildSessionPrimaryToken(DWORD childSessionId) {
    HANDLE userToken = nullptr;
    HANDLE primaryToken = nullptr;

    // Preferred path (service / SE_TCB_NAME): query child session user token directly.
    if (WTSQueryUserToken(childSessionId, &userToken)) {
        if (DuplicateTokenEx(
                userToken, MAXIMUM_ALLOWED, nullptr, SecurityIdentification, TokenPrimary, &primaryToken)) {
            CloseHandle(userToken);
            return primaryToken;
        }
        CloseHandle(userToken);
    }

    // Fallback path (elevated desktop host): clone current token and retarget TokenSessionId.
    HANDLE procToken = nullptr;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_DUPLICATE | TOKEN_ASSIGN_PRIMARY | TOKEN_QUERY | TOKEN_ADJUST_SESSIONID, &procToken)) {
        return nullptr;
    }
    if (!DuplicateTokenEx(
            procToken, MAXIMUM_ALLOWED, nullptr, SecurityIdentification, TokenPrimary, &primaryToken)) {
        CloseHandle(procToken);
        return nullptr;
    }
    CloseHandle(procToken);

    if (!SetTokenInformation(primaryToken, TokenSessionId, &childSessionId, sizeof(childSessionId))) {
        CloseHandle(primaryToken);
        return nullptr;
    }
    return primaryToken;
}

bool LaunchInChildSession(DWORD childSessionId, const HostArgs& args, HANDLE* outProcessHandle) {
    HANDLE primaryToken = ObtainChildSessionPrimaryToken(childSessionId);
    if (!primaryToken) {
        return false;
    }

    LPVOID envBlock = nullptr;
    CreateEnvironmentBlock(&envBlock, primaryToken, FALSE);

    std::wstring cmdLine = L"\"" + args.pythonPath + L"\" \"" + args.enginePath +
                           L"\" --python-path \"" + args.pythonPath +
                           L"\" --port " + std::to_wstring(args.port);
    std::vector<wchar_t> mutableCmd(cmdLine.begin(), cmdLine.end());
    mutableCmd.push_back(L'\0');

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.lpDesktop = const_cast<LPWSTR>(L"winsta0\\default");

    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessAsUserW(
        primaryToken,
        nullptr,
        mutableCmd.data(),
        nullptr,
        nullptr,
        FALSE,
        CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW,
        envBlock,
        nullptr,
        &si,
        &pi);

    if (envBlock) {
        DestroyEnvironmentBlock(envBlock);
    }
    CloseHandle(primaryToken);

    if (!ok) {
        return false;
    }
    CloseHandle(pi.hThread);
    if (outProcessHandle) {
        *outProcessHandle = pi.hProcess;
    } else {
        CloseHandle(pi.hProcess);
    }
    return true;
}

struct PipAppState {
    HostArgs args;
    HWND mainHwnd = nullptr;
    HWND axHwnd = nullptr;
    HANDLE childEngineProc = nullptr;
    std::atomic<DWORD> childSessionId{0};
    std::atomic<bool> engineLaunched{false};
    std::atomic<bool> stopPipeServer{false};
};

void RunNamedPipeControlLoop(PipAppState* state) {
    std::wstring pipeName = L"\\\\.\\pipe\\AstronRpaPipHost_" + std::to_wstring(state->args.port);
    while (!state->stopPipeServer.load()) {
        HANDLE pipe = CreateNamedPipeW(
            pipeName.c_str(),
            PIPE_ACCESS_DUPLEX,
            PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
            4,
            4096,
            4096,
            500,
            nullptr);
        if (pipe == INVALID_HANDLE_VALUE) {
            Sleep(200);
            continue;
        }

        BOOL connected = ConnectNamedPipe(pipe, nullptr) ? TRUE : (GetLastError() == ERROR_PIPE_CONNECTED);
        if (connected && !state->stopPipeServer.load()) {
            char buf[512] = {};
            DWORD bytesRead = 0;
            if (ReadFile(pipe, buf, sizeof(buf) - 1, &bytesRead, nullptr) && bytesRead > 0) {
                std::string cmd(buf, bytesRead);
                std::string reply;
                if (cmd.find("SHUTDOWN") != std::string::npos) {
                    reply = "{\"ok\":true,\"action\":\"shutdown\"}\n";
                    if (state->mainHwnd) {
                        PostMessageW(state->mainHwnd, WM_CLOSE, 0, 0);
                    }
                } else {
                    reply = "{\"ok\":true,\"session_id\":" +
                            std::to_string(state->childSessionId.load()) +
                            ",\"engine_launched\":" +
                            (state->engineLaunched.load() ? "true" : "false") +
                            ",\"port\":" + std::to_string(state->args.port) + "}\n";
                }
                DWORD written = 0;
                WriteFile(pipe, reply.data(), static_cast<DWORD>(reply.size()), &written, nullptr);
                FlushFileBuffers(pipe);
            }
        }
        DisconnectNamedPipe(pipe);
        CloseHandle(pipe);
    }
}

LRESULT CALLBACK PipWndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    auto* state = reinterpret_cast<PipAppState*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
    if (msg == WM_SIZE && state && state->axHwnd) {
        MoveWindow(state->axHwnd, 0, 0, LOWORD(lp), HIWORD(lp), TRUE);
        return 0;
    }
    if (msg == WM_TIMER && wp == 1 && state) {
        if (!state->engineLaunched.load()) {
            DWORD childSessionId = 0;
            if (WTSGetChildSessionId(&childSessionId) && childSessionId != 0) {
                state->childSessionId.store(childSessionId);
                if (LaunchInChildSession(childSessionId, state->args, &state->childEngineProc)) {
                    state->engineLaunched.store(true);
                    if (!state->args.autoCloseAfter) {
                        KillTimer(hwnd, 1);
                    }
                }
            }
        } else if (state->args.autoCloseAfter && state->childEngineProc) {
            if (WaitForSingleObject(state->childEngineProc, 0) == WAIT_OBJECT_0) {
                KillTimer(hwnd, 1);
                PostMessageW(hwnd, WM_CLOSE, 0, 0);
            }
        }
        return 0;
    }
    if (msg == WM_DESTROY) {
        if (state) {
            state->stopPipeServer.store(true);
            if (state->childEngineProc) {
                TerminateProcess(state->childEngineProc, 0);
                CloseHandle(state->childEngineProc);
                state->childEngineProc = nullptr;
            }
        }
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

}  // namespace

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE, PWSTR, int nCmdShow) {
    HostArgs args = ParseCommandLine();
    if (args.enginePath.empty() || args.pythonPath.empty()) {
        return 2;
    }

    if (!WTSEnableChildSessions(TRUE)) {
        return 3;
    }

    if (FAILED(OleInitialize(nullptr))) {
        return 4;
    }
    AtlAxWinInit();

    WNDCLASSW wc{};
    wc.lpfnWndProc = PipWndProc;
    wc.hInstance = hInst;
    wc.lpszClassName = kPipWindowClass;
    wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    RegisterClassW(&wc);

    PipAppState state{};
    state.args = args;

    HWND hwnd = CreateWindowExW(
        0,
        kPipWindowClass,
        kPipWindowTitle,
        WS_OVERLAPPEDWINDOW,
        CW_USEDEFAULT,
        CW_USEDEFAULT,
        args.width,
        args.height,
        nullptr,
        nullptr,
        hInst,
        nullptr);
    if (!hwnd) {
        OleUninitialize();
        return 5;
    }
    state.mainHwnd = hwnd;
    SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(&state));

    // Host MsTscAx ActiveX RDP control inside the PiP window
    state.axHwnd = CreateWindowExW(
        0,
        L"AtlAxWin140",
        L"MsTscAx.MsTscAx.10",
        WS_CHILD | WS_VISIBLE,
        0,
        0,
        args.width,
        args.height,
        hwnd,
        nullptr,
        hInst,
        nullptr);

    if (state.axHwnd) {
        CComPtr<IUnknown> unk;
        if (SUCCEEDED(AtlAxGetControl(state.axHwnd, &unk)) && unk) {
            CComPtr<IDispatch> rdpDisp;
            if (SUCCEEDED(unk->QueryInterface(IID_IDispatch, reinterpret_cast<void**>(&rdpDisp))) && rdpDisp) {
                CComVariant server(L"localhost");
                CComVariant w(args.width);
                CComVariant h(args.height);
                SetDispatchProperty(rdpDisp, L"Server", &server);
                SetDispatchProperty(rdpDisp, L"DesktopWidth", &w);
                SetDispatchProperty(rdpDisp, L"DesktopHeight", &h);

                // Prefer IMsRdpExtendedSettings::put_Property(L"ConnectToChildSession", VARIANT_TRUE)
                CComVariant enableChild(true);
                bool childPropSet = false;
                CComPtr<IMsRdpExtendedSettingsCompat> extSettings;
                if (SUCCEEDED(unk->QueryInterface(
                        __uuidof(IMsRdpExtendedSettingsCompat), reinterpret_cast<void**>(&extSettings))) &&
                    extSettings) {
                    CComBSTR propName(L"ConnectToChildSession");
                    childPropSet = SUCCEEDED(extSettings->put_Property(propName, &enableChild));
                }
                if (!childPropSet) {
                    SetDispatchProperty(rdpDisp, L"ConnectToChildSession", &enableChild);
                }
                InvokeZeroArgMethod(rdpDisp, L"Connect");
            }
        }
    }

    std::thread pipeThread(RunNamedPipeControlLoop, &state);

    ShowWindow(hwnd, nCmdShow);
    UpdateWindow(hwnd);
    SetTimer(hwnd, 1, 500, nullptr);

    MSG msg{};
    while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }

    // Wake and cleanly join the pipe thread before stack-allocated `state` is destroyed
    state.stopPipeServer.store(true);
    std::wstring wakePipeName = L"\\\\.\\pipe\\AstronRpaPipHost_" + std::to_wstring(state.args.port);
    HANDLE wakeHandle = CreateFileW(wakePipeName.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, 0, nullptr);
    if (wakeHandle != INVALID_HANDLE_VALUE) {
        CloseHandle(wakeHandle);
    }
    if (pipeThread.joinable()) {
        pipeThread.join();
    }

    OleUninitialize();
    return 0;
}

#endif  // _WIN32
