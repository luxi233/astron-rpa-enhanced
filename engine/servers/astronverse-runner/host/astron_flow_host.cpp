// Native Win32 Prebuilt Flow Host Launcher for AstronRPA Standalone EXE Exports.
// Compiled during CI/build.bat via MSVC into astron_flow_host.exe (~160 KB, static CRT).
// Supports:
//   1. Single-file PE Overlay mode: detects 96-byte ASTRON_BUNDLE_V1 footer appended to this EXE,
//      extracts the embedded ZIP once into %LOCALAPPDATA%\AstronRPA\Apps\<stem>_<hash12>\,
//      and skips extraction on subsequent launches via marker file.
//   2. Directory fallback mode: runs serve.py / serve.pyc directly beside the EXE.

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

namespace fs = std::filesystem;

namespace {

constexpr char kOverlayMagic[16] = {
    'A', 'S', 'T', 'R', 'O', 'N', '_', 'B',
    'U', 'N', 'D', 'L', 'E', '_', 'V', '1'
};

#pragma pack(push, 1)
struct AstronBundleFooter {
    char magic[16];
    uint64_t payload_offset;
    uint64_t payload_size;
    char sha256[64];
};
#pragma pack(pop)

static_assert(sizeof(AstronBundleFooter) == 96, "AstronBundleFooter must be 96 bytes");

std::wstring utf8_to_wide(const std::string& input) {
    if (input.empty()) {
        return L"";
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, input.c_str(), static_cast<int>(input.size()), nullptr, 0);
    if (len <= 0) {
        return L"";
    }
    std::wstring out(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, input.c_str(), static_cast<int>(input.size()), out.data(), len);
    return out;
}

std::string trim_ascii(const std::string& s) {
    size_t start = 0;
    while (start < s.size() && std::isspace(static_cast<unsigned char>(s[start]))) {
        ++start;
    }
    size_t end = s.size();
    while (end > start && std::isspace(static_cast<unsigned char>(s[end - 1]))) {
        --end;
    }
    return s.substr(start, end - start);
}

std::string to_lower_ascii(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return s;
}

bool is_hex_string(const char* data, size_t len) {
    for (size_t i = 0; i < len; ++i) {
        unsigned char c = static_cast<unsigned char>(data[i]);
        if (!std::isxdigit(c)) {
            return false;
        }
    }
    return true;
}

bool file_exists(const std::wstring& path) {
    if (path.empty()) {
        return false;
    }
    DWORD attrs = GetFileAttributesW(path.c_str());
    return attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_DIRECTORY) == 0;
}

std::wstring join_path(const std::wstring& a, const std::wstring& b) {
    if (a.empty()) {
        return b;
    }
    if (a.back() == L'\\' || a.back() == L'/') {
        return a + b;
    }
    return a + L"\\" + b;
}

std::wstring get_env_wide(const wchar_t* name) {
    DWORD needed = GetEnvironmentVariableW(name, nullptr, 0);
    if (needed == 0) {
        return L"";
    }
    std::wstring buf(needed, L'\0');
    DWORD written = GetEnvironmentVariableW(name, buf.data(), needed);
    if (written == 0) {
        return L"";
    }
    buf.resize(written);
    return buf;
}

std::wstring get_exe_path() {
    std::wstring buf(MAX_PATH, L'\0');
    for (;;) {
        DWORD copied = GetModuleFileNameW(nullptr, buf.data(), static_cast<DWORD>(buf.size()));
        if (copied == 0) {
            return L"";
        }
        if (copied < buf.size() - 1) {
            buf.resize(copied);
            return buf;
        }
        buf.resize(buf.size() * 2);
    }
}

std::wstring dirname_of(const std::wstring& path) {
    size_t pos = path.find_last_of(L"\\/");
    if (pos == std::wstring::npos) {
        return L".";
    }
    return path.substr(0, pos);
}

std::wstring sanitize_stem(const std::wstring& exe_path) {
    fs::path p(exe_path);
    std::wstring stem = p.stem().wstring();
    std::wstring out;
    out.reserve(stem.size());
    for (wchar_t ch : stem) {
        if (ch == L'\\' || ch == L'/' || ch == L':' || ch == L'*' ||
            ch == L'?' || ch == L'"' || ch == L'<' || ch == L'>' || ch == L'|' || ch == L' ') {
            out.push_back(L'_');
        } else {
            out.push_back(ch);
        }
    }
    if (out.empty()) {
        return L"AstronApp";
    }
    if (out.size() > 48) {
        out.resize(48);
    }
    return out;
}

std::wstring quote_arg(const std::wstring& arg) {
    if (arg.empty()) {
        return L"\"\"";
    }
    if (arg.find_first_of(L" \t\"") == std::wstring::npos) {
        return arg;
    }
    std::wstring out = L"\"";
    size_t backslashes = 0;
    for (wchar_t ch : arg) {
        if (ch == L'\\') {
            ++backslashes;
        } else if (ch == L'"') {
            out.append(backslashes * 2 + 1, L'\\');
            out.push_back(L'"');
            backslashes = 0;
        } else {
            out.append(backslashes, L'\\');
            out.push_back(ch);
            backslashes = 0;
        }
    }
    out.append(backslashes * 2, L'\\');
    out.push_back(L'"');
    return out;
}

std::wstring escape_ps_single_quoted(const std::wstring& s) {
    std::wstring out;
    out.reserve(s.size() + 8);
    for (wchar_t ch : s) {
        if (ch == L'\'') {
            out += L"''";
        } else {
            out.push_back(ch);
        }
    }
    return out;
}

bool run_hidden_process(const std::wstring& cmdline, const std::wstring& cwd) {
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    PROCESS_INFORMATION pi{};
    std::vector<wchar_t> mutable_cmd(cmdline.begin(), cmdline.end());
    mutable_cmd.push_back(L'\0');

    BOOL ok = CreateProcessW(
        nullptr,
        mutable_cmd.data(),
        nullptr,
        nullptr,
        FALSE,
        CREATE_NO_WINDOW,
        nullptr,
        cwd.empty() ? nullptr : cwd.c_str(),
        &si,
        &pi);
    if (!ok) {
        return false;
    }
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD exit_code = 1;
    GetExitCodeProcess(pi.hProcess, &exit_code);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return exit_code == 0;
}

bool detect_overlay_footer(const std::wstring& exe_path, AstronBundleFooter& footer_out) {
    std::ifstream in(exe_path, std::ios::binary | std::ios::ate);
    if (!in.is_open()) {
        return false;
    }
    std::streamoff file_size = in.tellg();
    if (file_size < static_cast<std::streamoff>(sizeof(AstronBundleFooter))) {
        return false;
    }
    in.seekg(file_size - static_cast<std::streamoff>(sizeof(AstronBundleFooter)), std::ios::beg);
    AstronBundleFooter footer{};
    in.read(reinterpret_cast<char*>(&footer), sizeof(footer));
    if (!in || in.gcount() != static_cast<std::streamsize>(sizeof(footer))) {
        return false;
    }
    if (std::memcmp(footer.magic, kOverlayMagic, sizeof(kOverlayMagic)) != 0) {
        return false;
    }
    if (footer.payload_offset == 0 || footer.payload_size == 0) {
        return false;
    }
    uint64_t total_size = static_cast<uint64_t>(file_size);
    if (footer.payload_offset > total_size ||
        footer.payload_size > total_size ||
        footer.payload_offset + footer.payload_size + sizeof(AstronBundleFooter) != total_size) {
        return false;
    }
    if (!is_hex_string(footer.sha256, sizeof(footer.sha256))) {
        return false;
    }
    footer_out = footer;
    return true;
}

bool find_serve_entry(const std::wstring& dir, std::wstring& serve_out) {
    std::wstring py = join_path(dir, L"serve.py");
    if (file_exists(py)) {
        serve_out = py;
        return true;
    }
    std::wstring pyc = join_path(dir, L"serve.pyc");
    if (file_exists(pyc)) {
        serve_out = pyc;
        return true;
    }
    return false;
}

bool extract_overlay_to_cache(
    const std::wstring& exe_path,
    const AstronBundleFooter& footer,
    std::wstring& cache_dir_out,
    std::wstring& error_out) {
    std::string hash12_ascii(footer.sha256, 12);
    std::wstring hash12 = utf8_to_wide(to_lower_ascii(hash12_ascii));
    std::wstring stem = sanitize_stem(exe_path);

    std::wstring base_root = get_env_wide(L"LOCALAPPDATA");
    if (base_root.empty()) {
        base_root = get_env_wide(L"TEMP");
    }
    if (base_root.empty()) {
        base_root = dirname_of(exe_path);
    }

    fs::path cache_path = fs::path(base_root) / L"AstronRPA" / L"Apps" / (stem + L"_" + hash12);
    std::wstring cache_dir = cache_path.wstring();
    std::wstring marker_path = join_path(cache_dir, L".astron_extracted_" + hash12);

    std::wstring existing_serve;
    if (file_exists(marker_path) && find_serve_entry(cache_dir, existing_serve)) {
        cache_dir_out = cache_dir;
        return true;
    }

    std::error_code ec;
    fs::create_directories(cache_path, ec);
    if (ec) {
        error_out = L"无法创建本地运行缓存目录：" + cache_dir;
        return false;
    }

    std::wstring zip_path = join_path(cache_dir, L".bundle_payload.zip");
    {
        std::ifstream in(exe_path, std::ios::binary);
        std::ofstream out(zip_path, std::ios::binary | std::ios::trunc);
        if (!in.is_open() || !out.is_open()) {
            error_out = L"无法读取内嵌应用包或写入临时解压文件。";
            return false;
        }
        in.seekg(static_cast<std::streamoff>(footer.payload_offset), std::ios::beg);
        std::vector<char> buf(1024 * 1024);
        uint64_t remaining = footer.payload_size;
        while (remaining > 0) {
            size_t chunk = static_cast<size_t>(std::min<uint64_t>(remaining, buf.size()));
            in.read(buf.data(), static_cast<std::streamsize>(chunk));
            std::streamsize got = in.gcount();
            if (got <= 0) {
                error_out = L"内嵌应用包数据不完整，可能文件已损坏。";
                return false;
            }
            out.write(buf.data(), got);
            if (!out) {
                error_out = L"写入临时解压文件失败，请检查磁盘空间。";
                return false;
            }
            remaining -= static_cast<uint64_t>(got);
        }
    }

    // Extract via Windows 10/11 built-in tar.exe (fast), fallback to PowerShell Expand-Archive
    bool extracted = false;
    std::wstring tar_cmd = L"tar.exe -xf " + quote_arg(zip_path) + L" -C " + quote_arg(cache_dir);
    if (run_hidden_process(tar_cmd, cache_dir)) {
        extracted = find_serve_entry(cache_dir, existing_serve);
    }
    if (!extracted) {
        std::wstring ps_cmd =
            L"powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "
            L"\"Expand-Archive -LiteralPath '" + escape_ps_single_quoted(zip_path) +
            L"' -DestinationPath '" + escape_ps_single_quoted(cache_dir) + L"' -Force\"";
        if (run_hidden_process(ps_cmd, cache_dir)) {
            extracted = find_serve_entry(cache_dir, existing_serve);
        }
    }

    fs::remove(fs::path(zip_path), ec);

    if (!extracted) {
        error_out = L"解压内嵌应用资源失败，请确认磁盘空间充足且未被安全软件拦截。\n\n缓存目录：" + cache_dir;
        return false;
    }

    {
        std::ofstream marker(marker_path, std::ios::binary | std::ios::trunc);
        if (marker.is_open()) {
            marker.write(footer.sha256, sizeof(footer.sha256));
        }
    }
    cache_dir_out = cache_dir;
    return true;
}

std::map<std::string, std::string> parse_start_ini(const std::wstring& ini_path) {
    std::map<std::string, std::string> kv;
    std::ifstream in(ini_path, std::ios::binary);
    if (!in.is_open()) {
        return kv;
    }
    std::string line;
    bool first_line = true;
    while (std::getline(in, line)) {
        if (first_line) {
            first_line = false;
            if (line.size() >= 3 &&
                static_cast<unsigned char>(line[0]) == 0xEF &&
                static_cast<unsigned char>(line[1]) == 0xBB &&
                static_cast<unsigned char>(line[2]) == 0xBF) {
                line.erase(0, 3);
            }
        }
        std::string trimmed = trim_ascii(line);
        if (trimmed.empty() || trimmed[0] == '#' || trimmed[0] == ';' || trimmed[0] == '[') {
            continue;
        }
        size_t eq = trimmed.find('=');
        if (eq == std::string::npos) {
            continue;
        }
        std::string key = to_lower_ascii(trim_ascii(trimmed.substr(0, eq)));
        std::string val = trim_ascii(trimmed.substr(eq + 1));
        if (!key.empty()) {
            kv[key] = val;
        }
    }
    return kv;
}

bool is_truthy(const std::map<std::string, std::string>& kv, const std::string& key) {
    auto it = kv.find(key);
    if (it == kv.end()) {
        return false;
    }
    std::string v = to_lower_ascii(it->second);
    return v == "true" || v == "1" || v == "yes" || v == "on";
}

bool is_process_elevated() {
    BOOL is_admin = FALSE;
    SID_IDENTIFIER_AUTHORITY nt_authority = SECURITY_NT_AUTHORITY;
    PSID admin_group = nullptr;
    if (AllocateAndInitializeSid(
            &nt_authority,
            2,
            SECURITY_BUILTIN_DOMAIN_RID,
            DOMAIN_ALIAS_RID_ADMINS,
            0, 0, 0, 0, 0, 0,
            &admin_group)) {
        CheckTokenMembership(nullptr, admin_group, &is_admin);
        FreeSid(admin_group);
    }
    return is_admin == TRUE;
}

std::wstring resolve_python_exe(
    const std::wstring& bundle_dir,
    const std::wstring& exe_dir,
    const std::map<std::string, std::string>& ini) {
    std::vector<std::wstring> candidates;

    // 1. Portable bundled runtime inside extracted bundle or EXE folder (highest priority)
    auto rt_it = ini.find("runtime_dir");
    if (rt_it != ini.end() && !rt_it->second.empty()) {
        std::wstring rt_rel = utf8_to_wide(rt_it->second);
        candidates.push_back(join_path(join_path(bundle_dir, rt_rel), L"python.exe"));
        if (exe_dir != bundle_dir) {
            candidates.push_back(join_path(join_path(exe_dir, rt_rel), L"python.exe"));
        }
    }
    candidates.push_back(join_path(join_path(bundle_dir, L"runtime"), L"python.exe"));
    candidates.push_back(join_path(join_path(bundle_dir, L"python_core"), L"python.exe"));
    if (exe_dir != bundle_dir) {
        candidates.push_back(join_path(join_path(exe_dir, L"runtime"), L"python.exe"));
        candidates.push_back(join_path(join_path(exe_dir, L"python_core"), L"python.exe"));
    }

    // 2. Explicit python_exe recorded in start.ini during export
    auto py_it = ini.find("python_exe");
    if (py_it != ini.end() && !py_it->second.empty()) {
        candidates.push_back(utf8_to_wide(py_it->second));
    }

    // 3. Installed Astron RPA python_core under %APPDATA% / %LOCALAPPDATA%
    std::wstring appdata = get_env_wide(L"APPDATA");
    if (!appdata.empty()) {
        candidates.push_back(join_path(appdata, L"astron-rpa\\python_core\\python.exe"));
    }
    std::wstring local_appdata = get_env_wide(L"LOCALAPPDATA");
    if (!local_appdata.empty()) {
        candidates.push_back(join_path(local_appdata, L"astron-rpa\\python_core\\python.exe"));
    }

    for (const auto& cand : candidates) {
        if (file_exists(cand)) {
            return cand;
        }
    }

    // 4. Fallback to python.exe on system PATH
    wchar_t found[MAX_PATH * 4] = {0};
    DWORD n = SearchPathW(nullptr, L"python.exe", nullptr, static_cast<DWORD>(std::size(found)), found, nullptr);
    if (n > 0 && n < std::size(found)) {
        return std::wstring(found, n);
    }
    return L"";
}

}  // namespace

int wmain(int argc, wchar_t* argv[]) {
    bool already_restarted = false;
    bool wants_console = false;
    bool wants_explicit_console = false;
    std::vector<std::wstring> forwarded_args;
    for (int i = 1; i < argc; ++i) {
        std::wstring a = argv[i];
        if (a == L"--astron-elevated") {
            already_restarted = true;
        } else {
            if (a == L"--console") {
                wants_console = true;
                wants_explicit_console = true;
            } else if (a == L"--serve" || a == L"--no-ui" || a == L"--help" || a == L"-h") {
                wants_console = true;
            }
            forwarded_args.push_back(a);
        }
    }

    if (wants_console) {
        if (!AttachConsole(ATTACH_PARENT_PROCESS) && wants_explicit_console) {
            AllocConsole();
        }
        SetConsoleOutputCP(CP_UTF8);
        SetConsoleCP(CP_UTF8);
    }

    std::wstring exe_path = get_exe_path();
    std::wstring exe_dir = dirname_of(exe_path);
    std::wstring bundle_dir = exe_dir;

    AstronBundleFooter footer{};
    if (detect_overlay_footer(exe_path, footer)) {
        std::wstring extract_err;
        if (!extract_overlay_to_cache(exe_path, footer, bundle_dir, extract_err)) {
            MessageBoxW(nullptr, extract_err.c_str(), L"星辰RPA 独立应用", MB_OK | MB_ICONERROR);
            return 4;
        }
    }

    std::wstring ini_path = join_path(bundle_dir, L"start.ini");
    auto ini = parse_start_ini(ini_path);

    std::wstring app_title = L"星辰RPA 独立应用";
    auto name_it = ini.find("name");
    if (name_it != ini.end() && !name_it->second.empty()) {
        app_title = utf8_to_wide(name_it->second);
    }
    if (wants_console) {
        SetConsoleTitleW(app_title.c_str());
    }

    // Handle UAC elevation when run_as_admin=true in start.ini
    if (is_truthy(ini, "run_as_admin") && !is_process_elevated() && !already_restarted) {
        std::wstring params = L"--astron-elevated";
        for (const auto& a : forwarded_args) {
            params += L" " + quote_arg(a);
        }
        HINSTANCE rc = ShellExecuteW(
            nullptr,
            L"runas",
            exe_path.c_str(),
            params.c_str(),
            exe_dir.c_str(),
            SW_SHOWNORMAL);
        if (reinterpret_cast<intptr_t>(rc) > 32) {
            return 0;
        }
        MessageBoxW(
            nullptr,
            L"以管理员权限启动失败或被用户取消。",
            app_title.c_str(),
            MB_OK | MB_ICONWARNING);
        return 1;
    }

    std::wstring serve_entry;
    if (!find_serve_entry(bundle_dir, serve_entry)) {
        std::wstring msg = L"未找到流程入口文件 serve.py，请确认完整复制了导出的应用文件。\n\n目录：" + bundle_dir;
        MessageBoxW(nullptr, msg.c_str(), app_title.c_str(), MB_OK | MB_ICONERROR);
        return 2;
    }

    std::wstring python_exe = resolve_python_exe(bundle_dir, exe_dir, ini);
    if (python_exe.empty()) {
        std::wstring msg =
            L"未检测到星辰RPA 运行环境 (python_core)。\n\n"
            L"解决方法：\n"
            L"1. 在导出独立 EXE 时勾选「携带独立运行环境」；或\n"
            L"2. 在当前电脑安装星辰RPA 桌面客户端。";
        MessageBoxW(nullptr, msg.c_str(), app_title.c_str(), MB_OK | MB_ICONERROR);
        return 2;
    }

    SetEnvironmentVariableW(L"ASTRON_FLOW_EXE_DIR", exe_dir.c_str());
    SetEnvironmentVariableW(L"ASTRON_FLOW_BUNDLE_DIR", bundle_dir.c_str());
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");

    std::wstring cmdline = quote_arg(python_exe) + L" " + quote_arg(serve_entry);
    for (const auto& a : forwarded_args) {
        cmdline += L" " + quote_arg(a);
    }

    // Bind child process tree to a Job Object so killing or closing the host never leaves orphan python.exe processes
    HANDLE job = CreateJobObjectW(nullptr, nullptr);
    if (job) {
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION jeli{};
        jeli.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, &jeli, sizeof(jeli))) {
            CloseHandle(job);
            job = nullptr;
        }
    }

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    std::vector<wchar_t> mutable_cmd(cmdline.begin(), cmdline.end());
    mutable_cmd.push_back(L'\0');

    DWORD create_flags = job ? CREATE_SUSPENDED : 0;
    if (!wants_console) {
        create_flags |= CREATE_NO_WINDOW;
    }
    BOOL ok = CreateProcessW(
        python_exe.c_str(),
        mutable_cmd.data(),
        nullptr,
        nullptr,
        FALSE,
        create_flags,
        nullptr,
        exe_dir.c_str(),
        &si,
        &pi);
    if (!ok) {
        if (job) {
            CloseHandle(job);
        }
        std::wstring msg = L"启动 Python 运行时失败：\n" + python_exe;
        MessageBoxW(nullptr, msg.c_str(), app_title.c_str(), MB_OK | MB_ICONERROR);
        return 3;
    }

    if (job) {
        AssignProcessToJobObject(job, pi.hProcess);
        ResumeThread(pi.hThread);
    }

    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD exit_code = 0;
    GetExitCodeProcess(pi.hProcess, &exit_code);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    if (job) {
        CloseHandle(job);
    }
    return static_cast<int>(exit_code);
}
