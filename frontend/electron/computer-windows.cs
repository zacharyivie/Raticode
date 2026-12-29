// RT Computer Use's Windows helper. computer-windows.cjs compiles this file with the
// .NET Framework compiler that ships with Windows (csc.exe, C# 5) the first time a session
// needs it, and talks to it over stdin and stdout. It reads the screen and the window list
// and sends real pointer and key input with SendInput, as the user's own account, at the
// integrity level Raticode runs at. It never reads which keys the user presses.
//
// Requests are one line each, tab-separated: id, operation, arguments. Text arrives as
// hex UTF-16 code units, so no request needs escaping. Each reply is one JSON line with the
// same id; a reply with "bytes" is followed by that many raw BGRA bytes. Lines without an
// id are events: the user's own input while a watch runs, and display changes.
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

static class RtWindows
{
    // Rem's input carries this in dwExtraInfo, so the input watch tells it from the user's.
    static readonly IntPtr Mark = new IntPtr(0x52544355);
    static readonly object WriteLock = new object();
    static Stream Output;
    static readonly Dictionary<int, ushort> HeldScans = new Dictionary<int, ushort>();
    static readonly HashSet<int> HeldButtons = new HashSet<int>();
    static readonly HashSet<int> PressedKeys = new HashSet<int>();
    static volatile bool Watching;
    static IntPtr EventWindow = IntPtr.Zero;
    static WndProc EventProc;
    static uint OwnIntegrity;

    delegate IntPtr WndProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);
    delegate bool EnumProc(IntPtr hwnd, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential)] struct POINT { public int X; public int Y; }
    [StructLayout(LayoutKind.Sequential)] struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
    [StructLayout(LayoutKind.Sequential)] struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Explicit)] struct InputUnion { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
    [StructLayout(LayoutKind.Sequential)] struct INPUT { public uint type; public InputUnion u; }
    [StructLayout(LayoutKind.Sequential)] struct BITMAPINFOHEADER {
        public uint biSize; public int biWidth; public int biHeight; public ushort biPlanes; public ushort biBitCount;
        public uint biCompression; public uint biSizeImage; public int biXPelsPerMeter; public int biYPelsPerMeter; public uint biClrUsed; public uint biClrImportant;
    }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct WNDCLASS {
        public uint style; public WndProc lpfnWndProc; public int cbClsExtra; public int cbWndExtra; public IntPtr hInstance; public IntPtr hIcon;
        public IntPtr hCursor; public IntPtr hbrBackground; public string lpszMenuName; public string lpszClassName;
    }
    [StructLayout(LayoutKind.Sequential)] struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam; public uint time; public POINT pt; }
    [StructLayout(LayoutKind.Sequential)] struct RAWINPUTDEVICE { public ushort usUsagePage; public ushort usUsage; public uint dwFlags; public IntPtr hwndTarget; }
    [StructLayout(LayoutKind.Sequential)] struct RAWINPUTHEADER { public uint dwType; public uint dwSize; public IntPtr hDevice; public IntPtr wParam; }

    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int index);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc proc, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr parent, EnumProc proc, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hwnd, out RECT rect);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd, StringBuilder text, int max);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd, StringBuilder text, int max);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongW")] static extern int GetWindowLong(IntPtr hwnd, int index);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr hwnd, uint command);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr hwnd, int command);
    [DllImport("user32.dll")] static extern bool AttachThreadInput(uint attach, uint to, bool on);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern bool GetCursorPos(out POINT point);
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll", SetLastError = true)] static extern uint SendInput(uint count, INPUT[] inputs, int size);
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int vk);
    [DllImport("user32.dll")] static extern IntPtr GetKeyboardLayout(uint thread);
    [DllImport("user32.dll")] static extern short VkKeyScanEx(char character, IntPtr layout);
    [DllImport("user32.dll")] static extern uint MapVirtualKeyEx(uint code, uint type, IntPtr layout);
    [DllImport("user32.dll")] static extern uint GetClipboardSequenceNumber();
    [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr hwnd);
    [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr hwnd, IntPtr dc);
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr hwnd, IntPtr dc, uint flags);
    [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleDC(IntPtr dc);
    [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleBitmap(IntPtr dc, int width, int height);
    [DllImport("gdi32.dll")] static extern IntPtr SelectObject(IntPtr dc, IntPtr item);
    [DllImport("gdi32.dll")] static extern bool BitBlt(IntPtr dest, int x, int y, int width, int height, IntPtr source, int sx, int sy, uint op);
    [DllImport("gdi32.dll")] static extern int GetDIBits(IntPtr dc, IntPtr bitmap, uint start, uint lines, byte[] bits, ref BITMAPINFOHEADER info, uint usage);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr item);
    [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr dc);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr hwnd, int attribute, out RECT value, int size);
    [DllImport("dwmapi.dll", EntryPoint = "DwmGetWindowAttribute")] static extern int DwmGetWindowInt(IntPtr hwnd, int attribute, out int value, int size);
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr process, uint flags, StringBuilder name, ref uint size);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern int GetApplicationUserModelId(IntPtr process, ref uint length, StringBuilder id);
    [DllImport("advapi32.dll")] static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);
    [DllImport("advapi32.dll")] static extern bool GetTokenInformation(IntPtr token, int kind, IntPtr data, int length, out int needed);
    [DllImport("advapi32.dll")] static extern IntPtr GetSidSubAuthority(IntPtr sid, uint index);
    [DllImport("advapi32.dll")] static extern IntPtr GetSidSubAuthorityCount(IntPtr sid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern ushort RegisterClass(ref WNDCLASS wc);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr CreateWindowEx(uint exStyle, string cls, string name, uint style, int x, int y, int w, int h, IntPtr parent, IntPtr menu, IntPtr instance, IntPtr param);
    [DllImport("user32.dll")] static extern IntPtr DefWindowProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] static extern int GetMessage(out MSG msg, IntPtr hwnd, uint min, uint max);
    [DllImport("user32.dll")] static extern bool TranslateMessage(ref MSG msg);
    [DllImport("user32.dll")] static extern IntPtr DispatchMessage(ref MSG msg);
    [DllImport("user32.dll")] static extern bool RegisterRawInputDevices(RAWINPUTDEVICE[] devices, uint count, uint size);
    [DllImport("user32.dll")] static extern uint GetRawInputData(IntPtr input, uint command, IntPtr data, ref uint size, uint headerSize);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern IntPtr GetModuleHandle(string name);

    const uint INPUT_MOUSE = 0, INPUT_KEYBOARD = 1;
    const uint MOVE = 0x1, LEFTDOWN = 0x2, LEFTUP = 0x4, RIGHTDOWN = 0x8, RIGHTUP = 0x10, MIDDLEDOWN = 0x20, MIDDLEUP = 0x40;
    const uint WHEEL = 0x800, HWHEEL = 0x1000, ABSOLUTE = 0x8000, VIRTUALDESK = 0x4000;
    const uint KEYUP = 0x2, EXTENDED = 0x1, UNICODE = 0x4, SCANCODE = 0x8;
    const int WS_EX_TOOLWINDOW = 0x80, WS_EX_TRANSPARENT = 0x20, WS_EX_LAYERED = 0x80000, WS_EX_TOPMOST = 0x8;
    const int WS_POPUP = unchecked((int)0x80000000), WS_CAPTION = 0xC00000;

    static void Main()
    {
        // Physical pixels everywhere, the same on every monitor (per-monitor aware v2, then
        // the older system-aware fallback).
        try { if (!SetProcessDpiAwarenessContext(new IntPtr(-4))) SetProcessDPIAware(); }
        catch (EntryPointNotFoundException) { SetProcessDPIAware(); }
        OwnIntegrity = Integrity(GetCurrentProcess());
        Output = Console.OpenStandardOutput();
        Thread events = new Thread(EventLoop);
        events.IsBackground = true;
        events.Start();
        TextReader input = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false));
        string line;
        while ((line = input.ReadLine()) != null)
        {
            string[] parts = line.Split('\t');
            if (parts.Length < 2) continue;
            string id = parts[0];
            try { Handle(id, parts); }
            catch (Exception error) { Reply(id, "{\"ok\":false,\"error\":" + Json(error.Message) + "}"); }
        }
        ReleaseAll();
    }

    static void Handle(string id, string[] p)
    {
        switch (p[1])
        {
            case "hello":
                Reply(id, "{\"ok\":true,\"pid\":" + System.Diagnostics.Process.GetCurrentProcess().Id + ",\"integrity\":" + OwnIntegrity + "}");
                break;
            case "screen":
                Reply(id, "{\"ok\":true,\"x\":" + GetSystemMetrics(76) + ",\"y\":" + GetSystemMetrics(77)
                    + ",\"width\":" + GetSystemMetrics(78) + ",\"height\":" + GetSystemMetrics(79) + ",\"monitors\":" + GetSystemMetrics(80) + "}");
                break;
            case "capture":
                Capture(id, I(p[2]), I(p[3]), I(p[4]), I(p[5]));
                break;
            case "printwindow":
                CaptureWindow(id, H(p[2]), I(p[3]), I(p[4]), I(p[5]), I(p[6]));
                break;
            case "windows":
                Reply(id, "{\"ok\":true,\"foreground\":" + Id(GetForegroundWindow()) + ",\"windows\":" + Windows() + "}");
                break;
            case "window":
                Reply(id, "{\"ok\":true,\"foreground\":" + Id(GetForegroundWindow()) + ",\"window\":" + OneWindow(H(p[2])) + "}");
                break;
            case "foreground":
                Reply(id, "{\"ok\":true,\"foreground\":" + Id(GetForegroundWindow()) + "}");
                break;
            case "pointer":
                {
                    POINT point;
                    if (!GetCursorPos(out point)) throw new Exception("Windows didn't report the pointer position.");
                    Reply(id, "{\"ok\":true,\"x\":" + point.X + ",\"y\":" + point.Y + "}");
                }
                break;
            case "move":
                Reply(id, Ok(MoveTo(I(p[2]), I(p[3]))));
                break;
            case "moveBy":
                Reply(id, Ok(Mouse(I(p[2]), I(p[3]), 0, MOVE)));
                break;
            case "button":
                Reply(id, Ok(Button(I(p[2]), p[3] == "1")));
                break;
            case "key":
                Reply(id, Ok(Key(I(p[2]), p[3] == "1")));
                break;
            case "layoutKey":
                LayoutKey(id, (char)I(p[2]));
                break;
            case "unicode":
                Reply(id, Ok(Unicode(p[2])));
                break;
            case "keysUp":
                Reply(id, "{\"ok\":true,\"up\":" + (KeysUp() ? "true" : "false") + "}");
                break;
            case "activate":
                Reply(id, "{\"ok\":true,\"foreground\":" + Id(Activate(H(p[2]))) + "}");
                break;
            case "clipboard":
                Reply(id, "{\"ok\":true,\"sequence\":" + GetClipboardSequenceNumber() + "}");
                break;
            case "watch":
                Watching = p[2] == "1";
                Reply(id, "{\"ok\":" + (EventWindow != IntPtr.Zero ? "true" : "false") + "}");
                break;
            case "release":
                ReleaseAll();
                Reply(id, "{\"ok\":true}");
                break;
            default:
                throw new Exception("Unknown request.");
        }
    }

    static int I(string text) { return int.Parse(text, System.Globalization.CultureInfo.InvariantCulture); }
    static IntPtr H(string text) { return new IntPtr(long.Parse(text, System.Globalization.CultureInfo.InvariantCulture)); }
    static string Id(IntPtr hwnd) { return (hwnd.ToInt64() & 0xFFFFFFFFL).ToString(System.Globalization.CultureInfo.InvariantCulture); }
    static string Ok(bool sent) { return "{\"ok\":true,\"sent\":" + (sent ? "true" : "false") + "}"; }

    static void Write(byte[] header, byte[] body)
    {
        lock (WriteLock)
        {
            Output.Write(header, 0, header.Length);
            if (body != null) Output.Write(body, 0, body.Length);
            Output.Flush();
        }
    }

    static void Reply(string id, string json)
    {
        Write(Encoding.UTF8.GetBytes(json.Insert(1, "\"id\":" + Json(id) + ",") + "\n"), null);
    }

    static void Event(string json) { Write(Encoding.UTF8.GetBytes(json + "\n"), null); }

    static string Json(string text)
    {
        StringBuilder result = new StringBuilder("\"");
        foreach (char c in text ?? "")
        {
            if (c == '"' || c == '\\') result.Append('\\').Append(c);
            else if (c < 0x20 || (c >= 0xD800 && c <= 0xDFFF) || c == 0x2028 || c == 0x2029) result.Append("\\u").Append(((int)c).ToString("x4"));
            else result.Append(c);
        }
        return result.Append('"').ToString();
    }

    // ---- Screen pixels ----

    static void Capture(string id, int x, int y, int width, int height)
    {
        if (width <= 0 || height <= 0 || (long)width * height > 64L * 1024 * 1024) throw new Exception("Invalid capture size.");
        IntPtr screen = GetDC(IntPtr.Zero);
        if (screen == IntPtr.Zero) throw new Exception("Windows refused the screen capture. The desktop may be locked.");
        try { SendBitmap(id, screen, x, y, width, height); }
        finally { ReleaseDC(IntPtr.Zero, screen); }
    }

    // A window's own pixels, even where another window covers it (PrintWindow with
    // PW_RENDERFULLCONTENT). x and y are screen coordinates inside the window.
    static void CaptureWindow(string id, IntPtr hwnd, int x, int y, int width, int height)
    {
        RECT outer;
        if (!IsWindow(hwnd) || !GetWindowRect(hwnd, out outer)) throw new Exception("The window closed.");
        int fullWidth = outer.Right - outer.Left, fullHeight = outer.Bottom - outer.Top;
        if (fullWidth <= 0 || fullHeight <= 0 || (long)fullWidth * fullHeight > 64L * 1024 * 1024) throw new Exception("Invalid window size.");
        IntPtr screen = GetDC(IntPtr.Zero);
        IntPtr dc = CreateCompatibleDC(screen);
        IntPtr bitmap = CreateCompatibleBitmap(screen, fullWidth, fullHeight);
        IntPtr old = SelectObject(dc, bitmap);
        try
        {
            if (!PrintWindow(hwnd, dc, 2)) throw new Exception("Windows couldn't draw the window.");
            SendBitmap(id, dc, x - outer.Left, y - outer.Top, width, height);
        }
        finally
        {
            SelectObject(dc, old);
            DeleteObject(bitmap);
            DeleteDC(dc);
            ReleaseDC(IntPtr.Zero, screen);
        }
    }

    static void SendBitmap(string id, IntPtr source, int x, int y, int width, int height)
    {
        IntPtr dc = CreateCompatibleDC(source);
        IntPtr bitmap = CreateCompatibleBitmap(source, width, height);
        IntPtr old = SelectObject(dc, bitmap);
        try
        {
            // SRCCOPY. Without CAPTUREBLT the pointer doesn't flicker; DWM already composes
            // layered windows into the screen.
            if (!BitBlt(dc, 0, 0, width, height, source, x, y, 0x00CC0020)) throw new Exception("Windows refused the screen capture. The desktop may be locked or a secure desktop may be showing.");
            SelectObject(dc, old);
            BITMAPINFOHEADER info = new BITMAPINFOHEADER();
            info.biSize = (uint)Marshal.SizeOf(typeof(BITMAPINFOHEADER));
            info.biWidth = width;
            info.biHeight = -height; // top-down rows
            info.biPlanes = 1;
            info.biBitCount = 32;
            byte[] pixels = new byte[width * height * 4];
            if (GetDIBits(dc, bitmap, 0, (uint)height, pixels, ref info, 0) != height) throw new Exception("Windows didn't return the screen pixels.");
            byte[] header = Encoding.UTF8.GetBytes("{\"id\":" + Json(id) + ",\"ok\":true,\"width\":" + width + ",\"height\":" + height + ",\"bytes\":" + pixels.Length + "}\n");
            Write(header, pixels);
        }
        finally
        {
            DeleteObject(bitmap);
            DeleteDC(dc);
        }
    }

    // ---- Windows on the desktop ----

    static string Windows()
    {
        List<IntPtr> handles = new List<IntPtr>();
        EnumWindows(delegate(IntPtr hwnd, IntPtr unused) { handles.Add(hwnd); return true; }, IntPtr.Zero);
        StringBuilder result = new StringBuilder("[");
        bool first = true;
        Dictionary<uint, string[]> processes = new Dictionary<uint, string[]>();
        // EnumWindows lists the top of the stack first.
        foreach (IntPtr hwnd in handles)
        {
            string window = Describe(hwnd, processes);
            if (window == null) continue;
            if (!first) result.Append(',');
            result.Append(window);
            first = false;
        }
        return result.Append(']').ToString();
    }

    static string OneWindow(IntPtr hwnd)
    {
        string window = IsWindow(hwnd) ? Describe(hwnd, new Dictionary<uint, string[]>()) : null;
        return window ?? "null";
    }

    // One visible top-level window, or null for one Rem never sees: hidden, minimized,
    // cloaked (on another virtual desktop, or a suspended app) or click-through.
    static string Describe(IntPtr hwnd, Dictionary<uint, string[]> processes)
    {
        if (!IsWindowVisible(hwnd) || IsIconic(hwnd)) return null;
        int cloaked;
        if (DwmGetWindowInt(hwnd, 14, out cloaked, 4) == 0 && cloaked != 0) return null;
        int exStyle = GetWindowLong(hwnd, -20);
        int style = GetWindowLong(hwnd, -16);
        if ((exStyle & WS_EX_TRANSPARENT) != 0 && (exStyle & WS_EX_LAYERED) != 0) return null;
        RECT rect;
        // The frame the user sees, without the invisible resize border.
        if (DwmGetWindowAttribute(hwnd, 9, out rect, Marshal.SizeOf(typeof(RECT))) != 0 && !GetWindowRect(hwnd, out rect)) return null;
        if (rect.Right <= rect.Left || rect.Bottom <= rect.Top) return null;
        StringBuilder title = new StringBuilder(512);
        GetWindowText(hwnd, title, title.Capacity);
        StringBuilder cls = new StringBuilder(256);
        GetClassName(hwnd, cls, cls.Capacity);
        uint pid;
        GetWindowThreadProcessId(hwnd, out pid);
        string className = cls.ToString();
        // A Store app's frame belongs to ApplicationFrameHost; the app itself owns the
        // CoreWindow inside it.
        if (className == "ApplicationFrameWindow")
        {
            uint framePid = pid;
            uint appPid = 0;
            EnumChildWindows(hwnd, delegate(IntPtr child, IntPtr unused)
            {
                StringBuilder childClass = new StringBuilder(64);
                GetClassName(child, childClass, childClass.Capacity);
                uint childPid;
                GetWindowThreadProcessId(child, out childPid);
                if (childClass.ToString() == "Windows.UI.Core.CoreWindow" && childPid != framePid) { appPid = childPid; return false; }
                return true;
            }, IntPtr.Zero);
            if (appPid != 0) pid = appPid;
        }
        string[] process;
        if (!processes.TryGetValue(pid, out process)) { process = Process(pid); processes[pid] = process; }
        bool popup = (exStyle & WS_EX_TOOLWINDOW) != 0 || className == "#32768"
            || ((style & WS_POPUP) != 0 && (style & WS_CAPTION) != WS_CAPTION && GetWindow(hwnd, 4) != IntPtr.Zero);
        return "{\"id\":" + Id(hwnd) + ",\"pid\":" + pid + ",\"title\":" + Json(title.ToString()) + ",\"cls\":" + Json(className)
            + ",\"exe\":" + Json(process[0]) + ",\"aumid\":" + Json(process[1]) + ",\"elevated\":" + process[2]
            + ",\"popup\":" + (popup ? "true" : "false") + ",\"topmost\":" + ((exStyle & WS_EX_TOPMOST) != 0 ? "true" : "false")
            + ",\"x\":" + rect.Left + ",\"y\":" + rect.Top + ",\"width\":" + (rect.Right - rect.Left) + ",\"height\":" + (rect.Bottom - rect.Top) + "}";
    }

    // The program's full path, its Store app ID and whether it runs above Raticode's
    // integrity level, where Windows drops Raticode's input (UIPI). A process Windows won't
    // describe counts as above.
    static string[] Process(uint pid)
    {
        IntPtr process = OpenProcess(0x1000, false, pid);
        if (process == IntPtr.Zero) return new string[] { "", "", "true" };
        try
        {
            StringBuilder name = new StringBuilder(1024);
            uint size = (uint)name.Capacity;
            string path = QueryFullProcessImageName(process, 0, name, ref size) ? name.ToString() : "";
            string aumid = "";
            try
            {
                StringBuilder app = new StringBuilder(256);
                uint length = (uint)app.Capacity;
                if (GetApplicationUserModelId(process, ref length, app) == 0) aumid = app.ToString();
            }
            catch (EntryPointNotFoundException) { }
            uint integrity = Integrity(process);
            return new string[] { path, aumid, integrity == 0 || integrity > OwnIntegrity ? "true" : "false" };
        }
        finally { CloseHandle(process); }
    }

    // The process's mandatory integrity level (0x2000 medium, 0x3000 high), or 0.
    static uint Integrity(IntPtr process)
    {
        IntPtr token;
        if (!OpenProcessToken(process, 0x8, out token)) return 0;
        IntPtr data = Marshal.AllocHGlobal(256);
        try
        {
            int needed;
            if (!GetTokenInformation(token, 25, data, 256, out needed)) return 0;
            IntPtr sid = Marshal.ReadIntPtr(data);
            int count = Marshal.ReadByte(GetSidSubAuthorityCount(sid));
            return (uint)Marshal.ReadInt32(GetSidSubAuthority(sid, (uint)(count - 1)));
        }
        finally { Marshal.FreeHGlobal(data); CloseHandle(token); }
    }

    // Windows lets a program bring another window forward only in some cases. Joining the
    // foreground window's input queue for a moment is one of them. The controller checks
    // that the window really took focus before it sends keys.
    static IntPtr Activate(IntPtr hwnd)
    {
        if (!IsWindow(hwnd)) return GetForegroundWindow();
        if (IsIconic(hwnd)) ShowWindow(hwnd, 9);
        if (SetForegroundWindow(hwnd) && GetForegroundWindow() == hwnd) return hwnd;
        uint unused;
        uint foreground = GetWindowThreadProcessId(GetForegroundWindow(), out unused);
        uint own = GetCurrentThreadId();
        bool attached = foreground != 0 && foreground != own && AttachThreadInput(own, foreground, true);
        try
        {
            BringWindowToTop(hwnd);
            SetForegroundWindow(hwnd);
        }
        finally { if (attached) AttachThreadInput(own, foreground, false); }
        return GetForegroundWindow();
    }

    // ---- Input ----

    static bool Send(INPUT[] inputs)
    {
        return SendInput((uint)inputs.Length, inputs, Marshal.SizeOf(typeof(INPUT))) == inputs.Length;
    }

    static bool Mouse(int dx, int dy, uint data, uint flags)
    {
        INPUT input = new INPUT();
        input.type = INPUT_MOUSE;
        input.u.mi.dx = dx;
        input.u.mi.dy = dy;
        input.u.mi.mouseData = data;
        input.u.mi.dwFlags = flags;
        input.u.mi.dwExtraInfo = Mark;
        return Send(new INPUT[] { input });
    }

    // An absolute move across the whole virtual desktop. The 0-65535 scale can round to a
    // neighbouring pixel, so the position is set exactly afterwards when it did.
    static bool MoveTo(int x, int y)
    {
        int left = GetSystemMetrics(76), top = GetSystemMetrics(77);
        int width = Math.Max(2, GetSystemMetrics(78)), height = Math.Max(2, GetSystemMetrics(79));
        int nx = (int)Math.Round((x - left) * 65535.0 / (width - 1));
        int ny = (int)Math.Round((y - top) * 65535.0 / (height - 1));
        if (!Mouse(nx, ny, 0, MOVE | ABSOLUTE | VIRTUALDESK)) return false;
        POINT point;
        if (GetCursorPos(out point) && (point.X != x || point.Y != y)) SetCursorPos(x, y);
        return true;
    }

    // X11's buttons: 1 left, 2 middle, 3 right, 4 and 5 scroll up and down, 6 and 7 left and
    // right. A scroll is one notch on the press; its release sends nothing.
    static bool Button(int button, bool down)
    {
        uint flags;
        switch (button)
        {
            case 1: flags = down ? LEFTDOWN : LEFTUP; break;
            case 2: flags = down ? MIDDLEDOWN : MIDDLEUP; break;
            case 3: flags = down ? RIGHTDOWN : RIGHTUP; break;
            case 4: return !down || Mouse(0, 0, 120, WHEEL);
            case 5: return !down || Mouse(0, 0, unchecked((uint)-120), WHEEL);
            case 6: return !down || Mouse(0, 0, unchecked((uint)-120), HWHEEL);
            case 7: return !down || Mouse(0, 0, 120, HWHEEL);
            default: throw new Exception("Unknown mouse button.");
        }
        bool sent = Mouse(0, 0, 0, flags);
        if (sent && down) HeldButtons.Add(button);
        if (sent && !down) HeldButtons.Remove(button);
        return sent;
    }

    static IntPtr ForegroundLayout()
    {
        uint unused;
        return GetKeyboardLayout(GetWindowThreadProcessId(GetForegroundWindow(), out unused));
    }

    static bool IsExtended(int vk)
    {
        switch (vk)
        {
            case 0x21: case 0x22: case 0x23: case 0x24: case 0x25: case 0x26: case 0x27: case 0x28:
            case 0x2D: case 0x2E: case 0x5B: case 0x5C: case 0x5D: case 0x6F: case 0x90: case 0xA3: case 0xA5:
                return true;
            default:
                return false;
        }
    }

    // One key by virtual-key code, with its scan code, so games that read scan codes see it.
    // 0x10D is Return on the number pad (an extended Return).
    static bool Key(int code, bool down)
    {
        bool pad = code == 0x10D;
        int vk = pad ? 0x0D : code;
        if (vk <= 0 || vk > 0xFE) throw new Exception("Unknown key.");
        INPUT input = new INPUT();
        input.type = INPUT_KEYBOARD;
        input.u.ki.wVk = (ushort)vk;
        // A layout switch can move the same virtual key to another physical key.
        // Repeats and release must use the scan code of the first successful press.
        ushort scan;
        if (!HeldScans.TryGetValue(code, out scan))
            scan = (ushort)(MapVirtualKeyEx((uint)vk, 0, ForegroundLayout()) & 0xFF);
        input.u.ki.wScan = scan;
        input.u.ki.dwFlags = (down ? 0 : KEYUP) | (pad || IsExtended(vk) ? EXTENDED : 0);
        input.u.ki.dwExtraInfo = Mark;
        bool sent = Send(new INPUT[] { input });
        if (sent && down) { HeldScans[code] = scan; PressedKeys.Add(vk); }
        if (sent && !down) HeldScans.Remove(code);
        return sent;
    }

    // The key the foreground window's keyboard layout types this character with, and
    // whether it needs Shift, Ctrl or Alt (AltGr) with it.
    static void LayoutKey(string id, char character)
    {
        short result = VkKeyScanEx(character, ForegroundLayout());
        if (result == -1) { Reply(id, "{\"ok\":true,\"vk\":0}"); return; }
        int state = (result >> 8) & 0xFF;
        Reply(id, "{\"ok\":true,\"vk\":" + (result & 0xFF) + ",\"shift\":" + ((state & 1) != 0 ? "true" : "false")
            + ",\"other\":" + ((state & 6) != 0 ? "true" : "false") + "}");
    }

    // One character as Unicode input: down and up for each UTF-16 code unit, given in hex.
    static bool Unicode(string hex)
    {
        List<INPUT> inputs = new List<INPUT>();
        for (int at = 0; at + 4 <= hex.Length; at += 4)
        {
            ushort unit = Convert.ToUInt16(hex.Substring(at, 4), 16);
            foreach (bool down in new bool[] { true, false })
            {
                INPUT input = new INPUT();
                input.type = INPUT_KEYBOARD;
                input.u.ki.wScan = unit;
                input.u.ki.dwFlags = UNICODE | (down ? 0 : KEYUP);
                input.u.ki.dwExtraInfo = Mark;
                inputs.Add(input);
            }
        }
        if (inputs.Count == 0 || inputs.Count > 8) throw new Exception("Invalid character.");
        // Every down before its up, in pairs, so a surrogate pair stays one character.
        List<INPUT> ordered = new List<INPUT>();
        for (int i = 0; i < inputs.Count; i += 2) ordered.Add(inputs[i]);
        for (int i = 1; i < inputs.Count; i += 2) ordered.Add(inputs[i]);
        return Send(ordered.ToArray());
    }

    // Whether every key Rem pressed this session is up again. Only Rem's own keys are
    // checked; the helper never reads the rest of the keyboard.
    static bool KeysUp()
    {
        foreach (int vk in PressedKeys) if ((GetAsyncKeyState(vk) & 0x8000) != 0) return false;
        return HeldScans.Count == 0;
    }

    static void ReleaseAll()
    {
        foreach (int button in new List<int>(HeldButtons)) { try { Button(button, false); } catch { } }
        List<int> keys = new List<int>(HeldScans.Keys);
        keys.Reverse();
        foreach (int code in keys) { try { Key(code, false); } catch { } }
    }

    // ---- Events: the user's own input while a watch runs, and display changes ----

    static void EventLoop()
    {
        EventProc = WindowEvent;
        WNDCLASS wc = new WNDCLASS();
        wc.lpfnWndProc = EventProc;
        wc.hInstance = GetModuleHandle(null);
        wc.lpszClassName = "RaticodeRtComputerUseEvents";
        RegisterClass(ref wc);
        // A hidden top-level window: display changes are broadcast only to top-level windows.
        IntPtr hwnd = CreateWindowEx(0x80, wc.lpszClassName, "", unchecked((uint)WS_POPUP), 0, 0, 0, 0, IntPtr.Zero, IntPtr.Zero, wc.hInstance, IntPtr.Zero);
        if (hwnd == IntPtr.Zero) return;
        RAWINPUTDEVICE[] devices = new RAWINPUTDEVICE[2];
        devices[0].usUsagePage = 1; devices[0].usUsage = 2; devices[0].dwFlags = 0x100; devices[0].hwndTarget = hwnd; // mouse, INPUTSINK
        devices[1].usUsagePage = 1; devices[1].usUsage = 6; devices[1].dwFlags = 0x100; devices[1].hwndTarget = hwnd; // keyboard, INPUTSINK
        if (RegisterRawInputDevices(devices, 2, (uint)Marshal.SizeOf(typeof(RAWINPUTDEVICE)))) EventWindow = hwnd;
        MSG msg;
        while (GetMessage(out msg, IntPtr.Zero, 0, 0) > 0)
        {
            TranslateMessage(ref msg);
            DispatchMessage(ref msg);
        }
    }

    static IntPtr WindowEvent(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam)
    {
        if (msg == 0x007E || msg == 0x02E0) Event("{\"event\":\"display\"}"); // WM_DISPLAYCHANGE, WM_DPICHANGED
        else if (msg == 0x00FF && Watching) RawInput(lParam); // WM_INPUT
        return DefWindowProc(hwnd, msg, wParam, lParam);
    }

    // Only what the takeover check needs: a key went down (never which), a button went
    // down, or the mouse moved by how much. Input with no device (hDevice 0) came from
    // SendInput, Rem's or another program's, as XTEST input does on X11; input carrying
    // Rem's mark is Rem's whatever device it reports.
    static void RawInput(IntPtr handle)
    {
        uint headerSize = (uint)Marshal.SizeOf(typeof(RAWINPUTHEADER));
        uint size = 0;
        GetRawInputData(handle, 0x10000003, IntPtr.Zero, ref size, headerSize);
        if (size == 0 || size > 1024) return;
        IntPtr data = Marshal.AllocHGlobal((int)size);
        try
        {
            if (GetRawInputData(handle, 0x10000003, data, ref size, headerSize) != size) return;
            RAWINPUTHEADER header = (RAWINPUTHEADER)Marshal.PtrToStructure(data, typeof(RAWINPUTHEADER));
            IntPtr body = new IntPtr(data.ToInt64() + headerSize);
            // RAWMOUSE's ulExtraInformation sits at 20, RAWKEYBOARD's ExtraInformation at 12.
            int extra = header.dwType == 0 ? Marshal.ReadInt32(body, 20) : header.dwType == 1 ? Marshal.ReadInt32(body, 12) : 0;
            string source = header.hDevice == IntPtr.Zero || extra == Mark.ToInt32() ? "own" : "device";
            if (header.dwType == 0)
            {
                // RAWMOUSE: usFlags, (pad), usButtonFlags, usButtonData, ulRawButtons, lLastX, lLastY.
                int flags = Marshal.ReadInt16(body, 0);
                int buttons = Marshal.ReadInt16(body, 4) & 0xFFFF;
                int dx = Marshal.ReadInt32(body, 12), dy = Marshal.ReadInt32(body, 16);
                bool absolute = (flags & 1) != 0;
                if ((buttons & 0x155) != 0) Event("{\"event\":\"input\",\"source\":\"" + source + "\",\"kind\":\"button\",\"press\":true}");
                if (dx != 0 || dy != 0) Event("{\"event\":\"input\",\"source\":\"" + source + "\",\"kind\":\"motion\",\"absolute\":" + (absolute ? "true" : "false") + ",\"dx\":" + dx + ",\"dy\":" + dy + "}");
            }
            else if (header.dwType == 1)
            {
                // RAWKEYBOARD: MakeCode, Flags. Bit 0 of Flags is the release.
                int flags = Marshal.ReadInt16(body, 2);
                if ((flags & 1) == 0) Event("{\"event\":\"input\",\"source\":\"" + source + "\",\"kind\":\"key\",\"press\":true}");
            }
        }
        finally { Marshal.FreeHGlobal(data); }
    }
}
