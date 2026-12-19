import Cocoa
import WebKit

// SpinList.app: a thin native shell. It launches the local SpinList engine (Python) if it isn't running,
// shows the UI in its own window, and shuts the engine down again when you quit.

let port = 8765
let baseURL = URL(string: "http://127.0.0.1:\(port)/")!
let healthURL = URL(string: "http://127.0.0.1:\(port)/api/health")!

func projectDir() -> String {
    let fm = FileManager.default
    if let res = Bundle.main.resourcePath,
       let s = try? String(contentsOfFile: res + "/project_path.txt", encoding: .utf8) {
        let p = s.trimmingCharacters(in: .whitespacesAndNewlines)
        if fm.fileExists(atPath: p + "/cratedeck") { return p }
    }
    for p in ["~/Desktop/CrateDeck", "~/SpinList", "~/Documents/SpinList", "~/Applications/SpinList", "~/BoothProof", "~/Documents/BoothProof", "~/Applications/BoothProof"] {
        let e = (p as NSString).expandingTildeInPath
        if fm.fileExists(atPath: e + "/cratedeck") { return e }
    }
    return ""
}

func serverAlive() -> Bool {
    var ok = false
    let sem = DispatchSemaphore(value: 0)
    var req = URLRequest(url: healthURL)
    req.timeoutInterval = 1.2
    URLSession.shared.dataTask(with: req) { data, resp, _ in
        if let h = resp as? HTTPURLResponse, h.statusCode == 200, data != nil { ok = true }
        sem.signal()
    }.resume()
    _ = sem.wait(timeout: .now() + 1.6)
    return ok
}

// ---- OLD-COPY CLEANUP (10 Oct 2026: "delete old versions automatically every time we update").
// On launch, an INSTALLED SpinList moves older or duplicate copies of itself, and old SpinList installer DMGs, to the
// Trash (restorable). It only touches apps whose bundle id is ours and DMGs named like ours; never a newer version,
// never the running app, never anything while running from a disk image or App Translocation.
let spinlistBundleID = "com.cratedeck.app"

func versionParts(_ v: String) -> [Int]? {
    let p = v.split(separator: ".").map { Int($0) }
    if p.isEmpty || p.count > 4 || p.contains(where: { $0 == nil }) { return nil }
    return p.map { $0! } + Array(repeating: 0, count: 4 - p.count)
}

func versionAtMost(_ a: String, _ b: String) -> Bool {        // a <= b
    guard let x = versionParts(a), let y = versionParts(b) else { return false }
    for (i, j) in zip(x, y) where i != j { return i < j }
    return true
}

/// Returns what should go to the Trash. Pure (no side effects) so it can be tested on scratch folders.
func oldCopies(runningApp: String, runningVersion: String, appDirs: [String], dmgDirs: [String]) -> [String] {
    let fm = FileManager.default
    let me = URL(fileURLWithPath: runningApp).resolvingSymlinksInPath().path
    if me.contains("/AppTranslocation/") || me.hasPrefix("/Volumes/") || versionParts(runningVersion) == nil { return [] }
    var out: [String] = []
    for dir in appDirs {
        for name in (try? fm.contentsOfDirectory(atPath: dir)) ?? [] where name.hasSuffix(".app") {
            let path = URL(fileURLWithPath: dir + "/" + name).resolvingSymlinksInPath().path
            if path == me { continue }
            guard let info = NSDictionary(contentsOfFile: path + "/Contents/Info.plist"),
                  info["CFBundleIdentifier"] as? String == spinlistBundleID,
                  let v = info["CFBundleShortVersionString"] as? String, versionAtMost(v, runningVersion) else { continue }
            out.append(path)
        }
    }
    let dmg = try! NSRegularExpression(pattern: "^SpinList-([0-9]+(?:\\.[0-9]+){1,3})-(arm64|intel|x86_64)(?:-[0-9]+)?\\.dmg$")
    for dir in dmgDirs {
        for name in (try? fm.contentsOfDirectory(atPath: dir)) ?? [] {
            let r = NSRange(name.startIndex..., in: name)
            guard let m = dmg.firstMatch(in: name, range: r), let vr = Range(m.range(at: 1), in: name),
                  versionAtMost(String(name[vr]), runningVersion) else { continue }
            var isDir: ObjCBool = false
            if fm.fileExists(atPath: dir + "/" + name, isDirectory: &isDir), !isDir.boolValue { out.append(dir + "/" + name) }
        }
    }
    return out
}

func cleanUpOldCopies(log: (String) -> Void) {
    guard let v = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String,
          Bundle.main.bundleIdentifier == spinlistBundleID else { return }
    let home = NSHomeDirectory()
    let running = Set(NSWorkspace.shared.runningApplications.compactMap { $0.bundleURL?.resolvingSymlinksInPath().path })
    for path in oldCopies(runningApp: Bundle.main.bundlePath, runningVersion: v,
                          appDirs: ["/Applications", home + "/Applications"], dmgDirs: [home + "/Downloads"]) {
        if running.contains(path) { continue }                    // an older copy that is open right now: leave it
        do { try FileManager.default.trashItem(at: URL(fileURLWithPath: path), resultingItemURL: nil); log("moved old copy to Trash: \(path)") }
        catch { log("could not move old copy to Trash: \(path) (\(error.localizedDescription))") }
    }
}

/// Hands the UI the real paths of songs and folders dragged in from Finder (a web page only gets nameless File objects).
/// Everything else (rows, playlists dragged inside the app) goes through WebKit as usual.
final class DropWebView: WKWebView {
    func filePaths(_ s: NSDraggingInfo) -> [String] {
        let urls = s.draggingPasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL] ?? []
        return urls.map { $0.path }
    }
    func uiReady() -> Bool { url?.host == "127.0.0.1" }
    func cssPoint(_ s: NSDraggingInfo) -> (Double, Double) {
        let p = convert(s.draggingLocation, from: nil)
        let y = isFlipped ? p.y : bounds.height - p.y
        let z = max(pageZoom, 0.1)
        return (Double(p.x / z), Double(y / z))
    }
    func js(_ code: String) { evaluateJavaScript(code, completionHandler: nil) }
    func hover(_ s: NSDraggingInfo) {
        let (x, y) = cssPoint(s)
        js("window.spinlistDragOver && spinlistDragOver(\(x), \(y))")
    }
    override func draggingEntered(_ s: NSDraggingInfo) -> NSDragOperation {
        if uiReady(), !filePaths(s).isEmpty { hover(s); return .copy }
        return super.draggingEntered(s)
    }
    override func draggingUpdated(_ s: NSDraggingInfo) -> NSDragOperation {
        if uiReady(), !filePaths(s).isEmpty { hover(s); return .copy }
        return super.draggingUpdated(s)
    }
    override func draggingExited(_ s: NSDraggingInfo?) {
        if let s = s, uiReady(), !filePaths(s).isEmpty { js("window.spinlistDragOver && spinlistDragOver(-1, -1)"); return }
        super.draggingExited(s)
    }
    override func prepareForDragOperation(_ s: NSDraggingInfo) -> Bool {
        if uiReady(), !filePaths(s).isEmpty { return true }
        return super.prepareForDragOperation(s)
    }
    override func performDragOperation(_ s: NSDraggingInfo) -> Bool {
        let paths = filePaths(s)
        guard uiReady(), !paths.isEmpty else { return super.performDragOperation(s) }
        let (x, y) = cssPoint(s)
        sendPaths(paths, x, y)
        return true
    }
    override func concludeDragOperation(_ s: NSDraggingInfo?) {
        if let s = s, uiReady(), !filePaths(s).isEmpty { return }
        super.concludeDragOperation(s)
    }
    func sendPaths(_ paths: [String], _ x: Double, _ y: Double) {
        guard let data = try? JSONSerialization.data(withJSONObject: paths), let json = String(data: data, encoding: .utf8) else { return }
        js("window.spinlistDropPaths && spinlistDropPaths(\(json), \(x), \(y))")
    }
}

// ---- language (Spanish version, 19 Oct 2026): native menus and dialogs follow the app's Language setting (the window reports it with
// op "lang"; "auto" or nothing = the Mac's language). Anything not listed here stays English.
let spanishText: [String: String] = [
    "Starting SpinList…": "Iniciando SpinList…",
    "SpinList engine not found.": "No se encontró el motor de SpinList.",
    "Please reinstall the app.": "Reinstala la app.",
    "Couldn’t start the engine.": "No se pudo iniciar el motor.",
    "SpinList didn’t start.": "SpinList no se inició.",
    "See ~/Library/Logs/SpinList.log": "Consulta ~/Library/Logs/SpinList.log",
    "Lost connection to the SpinList engine.": "Se perdió la conexión con el motor de SpinList.",
    "Quit and reopen the app.": "Cierra y vuelve a abrir la app.",
    "Add music to SpinList": "Agregar música a SpinList",
    "Add": "Agregar", "Choose": "Elegir",
    "Choose songs or folders. Folders are searched inside for MP3, WAV, AIFF, FLAC and M4A.": "Elige canciones o carpetas. Se buscan MP3, WAV, AIFF, FLAC y M4A dentro de las carpetas.",
    "OK": "OK", "Cancel": "Cancelar",
    "About SpinList": "Acerca de SpinList", "Hide SpinList": "Ocultar SpinList", "Hide Others": "Ocultar otros", "Quit SpinList": "Salir de SpinList",
    "Edit": "Edición", "Undo": "Deshacer", "Redo": "Rehacer", "Cut": "Cortar", "Copy": "Copiar", "Paste": "Pegar", "Select All": "Seleccionar todo",
    "View": "Visualización", "Reload": "Recargar", "Actual Size": "Tamaño real", "Zoom In": "Acercar", "Zoom Out": "Alejar", "Enter Full Screen": "Pantalla completa",
    "Window": "Ventana", "Minimize": "Minimizar", "Zoom": "Zoom",
]
func isSpanish() -> Bool {
    let pref = UserDefaults.standard.string(forKey: "SpinListLang") ?? "auto"
    if pref == "es" { return true }
    if pref == "en" { return false }
    return (Locale.preferredLanguages.first ?? "en").lowercased().hasPrefix("es")
}
func L(_ s: String) -> String { isSpanish() ? (spanishText[s] ?? s) : s }

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    var window: NSWindow!
    var web: DropWebView!
    var server: Process?
    var startedServer = false

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        let cfg = WKWebViewConfiguration()
        cfg.mediaTypesRequiringUserActionForPlayback = []
        cfg.preferences.setValue(true, forKey: "developerExtrasEnabled")
        cfg.userContentController.add(self, name: "spinlist")
        web = DropWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1440, height: 900),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "SpinList"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(red: 0.035, green: 0.035, blue: 0.039, alpha: 1)
        window.minSize = NSSize(width: 980, height: 620)
        window.contentView = web
        window.setFrameAutosaveName("BoothProofMain")
        if !window.setFrameUsingName("BoothProofMain") { window.center() }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        showSplash(L("Starting SpinList…"))
        DispatchQueue.global().async { self.boot() }
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 5) {
            cleanUpOldCopies { line in
                let d = Data("[app] \(line)\n".utf8)
                if let fh = FileHandle(forWritingAtPath: (("~/Library/Logs/SpinList.log") as NSString).expandingTildeInPath) {
                    fh.seekToEndOfFile(); fh.write(d)
                }
            }
        }
    }

    /// Bundled runtime (retail build) if present; otherwise the developer project folder + venv.
    func engine() -> (py: String, dir: String, env: [String: String])? {
        let fm = FileManager.default
        var env = ProcessInfo.processInfo.environment
        env["CRATEDECK_NO_BROWSER"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        if let res = Bundle.main.resourcePath,
           fm.isExecutableFile(atPath: res + "/python/bin/python3"), fm.fileExists(atPath: res + "/engine/cratedeck") {
            env["PYTHONPATH"] = res + "/site-packages:" + res + "/engine"
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PYTHONHOME"] = res + "/python"
            return (res + "/python/bin/python3", res, env)
        }
        let dir = projectDir()
        let py = dir + "/.venv/bin/python"
        if !dir.isEmpty, fm.isExecutableFile(atPath: py) { return (py, dir, env) }
        return nil
    }

    func boot() {
        if !serverAlive() {
            guard let eng = engine() else {
                DispatchQueue.main.async {
                    self.showSplash(L("SpinList engine not found.") + "<br><small>" + L("Please reinstall the app.") + "</small>")
                }
                return
            }
            let p = Process()
            p.executableURL = URL(fileURLWithPath: eng.py)
            p.arguments = ["-m", "cratedeck", String(port)]
            p.currentDirectoryURL = URL(fileURLWithPath: NSHomeDirectory())
            p.environment = eng.env
            let logDir = (("~/Library/Logs") as NSString).expandingTildeInPath
            let logPath = logDir + "/SpinList.log"
            FileManager.default.createFile(atPath: logPath, contents: nil)
            if let fh = FileHandle(forWritingAtPath: logPath) {
                fh.seekToEndOfFile()
                p.standardOutput = fh
                p.standardError = fh
            }
            do { try p.run() } catch {
                DispatchQueue.main.async { self.showSplash(L("Couldn’t start the engine.") + "<br><small>\(error.localizedDescription)</small>") }
                return
            }
            server = p
            startedServer = true
        }
        for _ in 0..<80 {                       // up to ~20 s
            if serverAlive() {
                DispatchQueue.main.async { self.web.load(URLRequest(url: baseURL)) }
                return
            }
            if let p = server, !p.isRunning { break }
            Thread.sleep(forTimeInterval: 0.25)
        }
        DispatchQueue.main.async {
            self.showSplash(L("SpinList didn’t start.") + "<br><small>" + L("See ~/Library/Logs/SpinList.log") + "</small>")
        }
    }

    func showSplash(_ msg: String) {
        let html = """
        <html><body style="margin:0;height:100vh;display:grid;place-items:center;background:#09090a;color:#f4f4f5;font:15px -apple-system,system-ui;text-align:center">
        <div><div style="width:14px;height:14px;border-radius:50%;background:#ff5a36;box-shadow:0 0 24px #ff5a36;margin:0 auto 22px"></div>
        <div style="font-weight:600;letter-spacing:-.01em">\(msg)</div></div></body></html>
        """
        web.loadHTMLString(html, baseURL: nil)
    }

    // ---- "Add music…": pick songs and/or folders; they go to the library like a Finder drop
    func userContentController(_ ucc: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any] else { return }
        if body["op"] as? String == "lang" {                    // the window's Language setting ("auto", "en" or "es"): menus follow it
            UserDefaults.standard.set(body["lang"] as? String ?? "auto", forKey: "SpinListLang")
            buildMenu()
            return
        }
        if body["op"] as? String == "pickFolder" {              // a folder or drive chosen in the standard Mac panel (2026-10-21; replaces typed paths); answer: spinlistFolderPicked(id, [paths])
            pickFolder(body)
            return
        }
        guard body["op"] as? String == "pick" else { return }
        let panel = NSOpenPanel()
        panel.title = L("Add music to SpinList")
        panel.prompt = L("Add")
        panel.message = L("Choose songs or folders. Folders are searched inside for MP3, WAV, AIFF, FLAC and M4A.")
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = true
        panel.beginSheetModal(for: window) { r in
            guard r == .OK, !panel.urls.isEmpty else { return }
            self.web.sendPaths(panel.urls.map { $0.path }, -1, -1)
        }
    }

    // ---- folder picker: OpenPanel for folders only. Mounted drives are in the sidebar and the panel opens on /Volumes (or the field's current
    // folder) so a USB stick or external disk is one click away. The window sends its own translated title/message/button.
    func pickFolder(_ body: [String: Any]) {
        let id = body["id"] as? Int ?? 0
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = (body["multiple"] as? Bool) ?? false
        panel.canCreateDirectories = ((body["purpose"] as? String) ?? "") == "backup" || ((body["purpose"] as? String) ?? "") == "stems"
        panel.resolvesAliases = true
        panel.showsHiddenFiles = false
        if let t = body["title"] as? String, !t.isEmpty { panel.title = t; panel.message = t }
        if let m = body["message"] as? String, !m.isEmpty { panel.message = m }
        panel.prompt = (body["button"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? L("Choose")
        let fm = FileManager.default
        var dir: URL? = nil
        if let s = body["start"] as? String, !s.isEmpty {
            var p = (s as NSString).expandingTildeInPath
            var isDir: ObjCBool = false
            while p.count > 1, !(fm.fileExists(atPath: p, isDirectory: &isDir) && isDir.boolValue) { p = (p as NSString).deletingLastPathComponent }
            if p.count > 1 { dir = URL(fileURLWithPath: p) }
        }
        if dir == nil {
            let vols = (try? fm.contentsOfDirectory(atPath: "/Volumes")) ?? []
            let external = vols.filter { v in !v.hasPrefix(".") && URL(fileURLWithPath: "/Volumes/" + v).resolvingSymlinksInPath().path != "/" }
            dir = external.isEmpty ? fm.urls(for: .musicDirectory, in: .userDomainMask).first : URL(fileURLWithPath: "/Volumes")
        }
        panel.directoryURL = dir
        let done: (NSApplication.ModalResponse) -> Void = { r in
            let paths = r == .OK ? panel.urls.map { $0.path } : []
            if let data = try? JSONSerialization.data(withJSONObject: paths), let json = String(data: data, encoding: .utf8) {
                self.web.js("window.spinlistFolderPicked && spinlistFolderPicked(\(id), \(json))")
            }
        }
        if let w = window { panel.beginSheetModal(for: w, completionHandler: done) } else { panel.begin(completionHandler: done) }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ note: Notification) {
        if startedServer, let p = server, p.isRunning {
            p.terminate()                       // SIGTERM: engine flushes and exits
            let deadline = Date().addingTimeInterval(2)
            while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
            if p.isRunning { kill(p.processIdentifier, SIGKILL) }
        }
    }

    // ---- links: keep localhost in-app, open everything else in the default browser
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, let host = url.host, host != "127.0.0.1", host != "localhost",
           url.scheme == "http" || url.scheme == "https" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        if let url = action.request.url, url.scheme == "mailto" {      // "¿Ves algo raro en la traducción?" (Preferences, Spanish): open the person's mail app
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 3.5) { webView.evaluateJavaScript("document.title + ' | rows=' + document.querySelectorAll('.row').length + ' nav=' + document.querySelectorAll('.nav').length + ' | ' + (document.querySelector('.toolbar h2')||{}).textContent") { r, _ in
            let line = "[app] loaded \(webView.url?.absoluteString ?? "?") -> \(r ?? "?")\n"
            if let d = line.data(using: .utf8), let fh = FileHandle(forWritingAtPath: (("~/Library/Logs/SpinList.log") as NSString).expandingTildeInPath) {
                fh.seekToEndOfFile(); fh.write(d)
            }
        } }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        showSplash(L("Lost connection to the SpinList engine.") + "<br><small>" + L("Quit and reopen the app.") + "</small>")
    }

    // ---- native dialogs (WKWebView ignores alert/confirm/prompt unless we implement these)
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = message; a.addButton(withTitle: L("OK"))
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = message
        a.addButton(withTitle: L("OK")); a.addButton(withTitle: L("Cancel"))
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert(); a.messageText = prompt
        a.addButton(withTitle: L("OK")); a.addButton(withTitle: L("Cancel"))
        let f = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        f.stringValue = defaultText ?? ""
        a.accessoryView = f
        a.window.initialFirstResponder = f
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn ? f.stringValue : nil) }
    }

    // ---- menus
    func buildMenu() {
        let main = NSMenu()
        func item(_ title: String, _ sel: Selector?, _ key: String = "", _ mods: NSEvent.ModifierFlags = .command) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: sel, keyEquivalent: key); i.keyEquivalentModifierMask = mods; return i
        }
        let app = NSMenuItem(); main.addItem(app)
        let am = NSMenu()
        am.addItem(item(L("About SpinList"), #selector(NSApplication.orderFrontStandardAboutPanel(_:))))
        am.addItem(.separator())
        am.addItem(item(L("Hide SpinList"), #selector(NSApplication.hide(_:)), "h"))
        am.addItem(item(L("Hide Others"), #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option]))
        am.addItem(.separator())
        am.addItem(item(L("Quit SpinList"), #selector(NSApplication.terminate(_:)), "q"))
        app.submenu = am

        let edit = NSMenuItem(); main.addItem(edit)
        let em = NSMenu(title: L("Edit"))
        em.addItem(item(L("Undo"), #selector(webUndo), "z"))                 // library undo/redo (ui/export_plus.js); text fields keep their own
        em.addItem(item(L("Redo"), #selector(webRedo), "z", [.command, .shift]))
        em.addItem(.separator())
        em.addItem(item(L("Cut"), #selector(NSText.cut(_:)), "x"))
        em.addItem(item(L("Copy"), #selector(NSText.copy(_:)), "c"))
        em.addItem(item(L("Paste"), #selector(NSText.paste(_:)), "v"))
        em.addItem(item(L("Select All"), #selector(NSText.selectAll(_:)), "a"))
        edit.submenu = em

        let view = NSMenuItem(); main.addItem(view)
        let vm = NSMenu(title: L("View"))
        vm.addItem(item(L("Reload"), #selector(reload), "r"))
        vm.addItem(item(L("Actual Size"), #selector(zoomReset), "0"))
        vm.addItem(item(L("Zoom In"), #selector(zoomIn), "+"))
        vm.addItem(item(L("Zoom Out"), #selector(zoomOut), "-"))
        vm.addItem(.separator())
        vm.addItem(item(L("Enter Full Screen"), #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control]))
        view.submenu = vm

        let win = NSMenuItem(); main.addItem(win)
        let wm = NSMenu(title: L("Window"))
        wm.addItem(item(L("Minimize"), #selector(NSWindow.performMiniaturize(_:)), "m"))
        wm.addItem(item(L("Zoom"), #selector(NSWindow.performZoom(_:))))
        win.submenu = wm
        NSApp.windowsMenu = wm
        NSApp.mainMenu = main
    }
    @objc func reload() { web.reload() }
    @objc func webUndo() { web.js("window.spinlistUndo ? spinlistUndo('menu') : document.execCommand('undo')") }
    @objc func webRedo() { web.js("window.spinlistRedo ? spinlistRedo('menu') : document.execCommand('redo')") }
    @objc func zoomIn() { web.pageZoom = min(web.pageZoom + 0.1, 2.0) }
    @objc func zoomOut() { web.pageZoom = max(web.pageZoom - 0.1, 0.6) }
    @objc func zoomReset() { web.pageZoom = 1.0 }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
