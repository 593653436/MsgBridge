/*
 * msgbridge_open.c -- Ultra-fast native Win32 launcher for MsgBridge v1.2.0.
 *
 * Cold-start target: <5 ms (zero Python/PyInstaller startup when daemon is alive).
 * - If MsgBridgeTrayWnd (--watch daemon) is running: hands off foreground rights
 *   via AllowSetForegroundWindow and sends the full .msg path via WM_COPYDATA,
 *   then exits immediately.
 * - Otherwise (daemon stopped or CLI flags like --selftest/--watch): transparently
 *   spawns sibling MsgBridge.exe with the original arguments.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>

#define COPYDATA_OPEN_MSG ((ULONG_PTR)0x4D534731u) /* "MSG1" */
#define MAX_CMD_CHARS 32768

static const wchar_t *skip_first_arg(const wchar_t *cmd) {
    const wchar_t *p = cmd;
    while (*p == L' ' || *p == L'\t') p++;
    if (*p == L'"') {
        p++;
        while (*p && *p != L'"') p++;
        if (*p == L'"') p++;
    } else {
        while (*p && *p != L' ' && *p != L'\t') p++;
    }
    while (*p == L' ' || *p == L'\t') p++;
    return p;
}

static int get_sibling_exe(wchar_t *out, DWORD cap) {
    DWORD n = GetModuleFileNameW(NULL, out, cap);
    if (n == 0 || n >= cap) return 0;
    wchar_t *slash = NULL;
    for (wchar_t *p = out; *p; p++) {
        if (*p == L'\\' || *p == L'/') slash = p;
    }
    if (!slash) return 0;
    const wchar_t *name = L"MsgBridge.exe";
    DWORD prefix_len = (DWORD)(slash - out + 1);
    DWORD name_len = (DWORD)lstrlenW(name);
    if (prefix_len + name_len + 1 > cap) return 0;
    lstrcpyW(slash + 1, name);
    return 1;
}

static int launch_sibling(const wchar_t *tail, int wait_exit) {
    wchar_t sibling[MAX_PATH];
    if (!get_sibling_exe(sibling, MAX_PATH)) return 2;

    HANDLE heap = GetProcessHeap();
    DWORD sib_len = (DWORD)lstrlenW(sibling);
    DWORD tail_len = (DWORD)lstrlenW(tail);
    DWORD total = sib_len + tail_len + 8;
    wchar_t *buf = (wchar_t *)HeapAlloc(heap, 0, total * sizeof(wchar_t));
    if (!buf) return 2;

    wchar_t *w = buf;
    *w++ = L'"';
    lstrcpyW(w, sibling);
    w += sib_len;
    *w++ = L'"';
    if (tail_len > 0) {
        *w++ = L' ';
        lstrcpyW(w, tail);
    } else {
        *w = L'\0';
    }

    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    SecureZeroMemory(&si, sizeof(si));
    SecureZeroMemory(&pi, sizeof(pi));
    si.cb = sizeof(si);

    BOOL ok = CreateProcessW(sibling, buf, NULL, NULL, FALSE, 0, NULL, NULL, &si, &pi);
    HeapFree(heap, 0, buf);
    if (!ok) return 3;

    DWORD exit_code = 0;
    if (wait_exit) {
        WaitForSingleObject(pi.hProcess, INFINITE);
        GetExitCodeProcess(pi.hProcess, &exit_code);
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return (int)exit_code;
}

static int send_path_to_daemon(HWND hwnd, const wchar_t *raw_path) {
    HANDLE heap = GetProcessHeap();
    wchar_t *full = (wchar_t *)HeapAlloc(heap, 0, MAX_CMD_CHARS * sizeof(wchar_t));
    if (!full) return 0;

    DWORD n = GetFullPathNameW(raw_path, MAX_CMD_CHARS, full, NULL);
    const wchar_t *payload = (n > 0 && n < MAX_CMD_CHARS) ? full : raw_path;
    DWORD chars = (DWORD)lstrlenW(payload);

    DWORD daemon_pid = 0;
    GetWindowThreadProcessId(hwnd, &daemon_pid);
    if (daemon_pid != 0) {
        AllowSetForegroundWindow(daemon_pid);
    }

    COPYDATASTRUCT cds;
    cds.dwData = COPYDATA_OPEN_MSG;
    cds.cbData = (chars + 1) * (DWORD)sizeof(wchar_t);
    cds.lpData = (PVOID)payload;

    DWORD_PTR res = 0;
    LRESULT sent = SendMessageTimeoutW(
        hwnd, WM_COPYDATA, 0, (LPARAM)&cds,
        SMTO_ABORTIFHUNG | SMTO_NORMAL, 2500, &res);

    HeapFree(heap, 0, full);
    return (sent != 0 && res == 1) ? 1 : 0;
}

static int is_selftest_arg(const wchar_t *arg) {
    return lstrcmpiW(arg, L"--selftest") == 0;
}

void WINAPI WinMainEntry(void) {
    const wchar_t *cmdline = GetCommandLineW();
    int argc = 0;
    LPWSTR *argv = CommandLineToArgvW(cmdline, &argc);

    if (!argv || argc < 2) {
        if (argv) LocalFree(argv);
        ExitProcess((UINT)launch_sibling(L"", 0));
    }

    int has_flag = 0;
    int wait_exit = 0;
    for (int i = 1; i < argc; i++) {
        if (argv[i][0] == L'-') {
            has_flag = 1;
            if (is_selftest_arg(argv[i])) wait_exit = 1;
        }
    }

    if (has_flag) {
        const wchar_t *tail = skip_first_arg(cmdline);
        LocalFree(argv);
        ExitProcess((UINT)launch_sibling(tail, wait_exit));
    }

    HWND hwnd = FindWindowW(L"MsgBridgeTrayWnd", NULL);
    if (hwnd != NULL) {
        int all_ok = 1;
        for (int i = 1; i < argc; i++) {
            if (!send_path_to_daemon(hwnd, argv[i])) {
                all_ok = 0;
                break;
            }
        }
        if (all_ok) {
            LocalFree(argv);
            ExitProcess(0);
        }
    }

    const wchar_t *tail = skip_first_arg(cmdline);
    LocalFree(argv);
    ExitProcess((UINT)launch_sibling(tail, 0));
}
