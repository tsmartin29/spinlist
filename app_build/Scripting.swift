// SpinList's AppleScript commands (1.1.0). The dictionary is app_build/SpinList.sdef (copied into Contents/Resources by the build
// scripts; Info.plist sets NSAppleScriptEnabled and OSAScriptingDefinition). Nothing in main.swift changes: the commands find the
// app's web view at run time, call the local engine's API (/api/script/*, cratedeck/routes_analysis.py) or the page's own
// window.spinlistScript functions (cratedeck/ui/parity.js).
//
//   tell application "SpinList" to search "daft punk"
//   tell application "SpinList" to open track "One More Time"
//   tell application "SpinList" to analyze                       -- every track that still needs it
//   tell application "SpinList" to analyze "Kerri" with again
//   tell application "SpinList" to export playlist "Friday" to "MYSTICK"
import Cocoa
import WebKit

enum SLScript {
    static func webView() -> WKWebView? {
        func find(_ v: NSView) -> WKWebView? {
            if let w = v as? WKWebView { return w }
            for s in v.subviews { if let w = find(s) { return w } }
            return nil
        }
        for w in NSApp.windows { if let c = w.contentView, let wv = find(c) { return wv } }
        return nil
    }

    /// The engine's API base, read from the page the app shows (so the port always matches the running engine).
    static func apiBase() -> String {
        if let u = webView()?.url, let h = u.host, let p = u.port, h == "127.0.0.1" || h == "localhost" { return "http://\(h):\(p)/api/" }
        return "http://127.0.0.1:8765/api/"
    }

    /// POST JSON to the engine and wait for the answer (the session's own queue delivers it, so waiting here cannot deadlock).
    static func post(_ path: String, _ body: [String: Any]) -> [String: Any]? {
        guard let url = URL(string: apiBase() + path) else { return nil }
        var req = URLRequest(url: url, timeoutInterval: 60)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        var out: [String: Any]? = nil
        let sem = DispatchSemaphore(value: 0)
        URLSession.shared.dataTask(with: req) { data, _, _ in
            if let d = data { out = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 65)
        return out
    }

    static func fail(_ cmd: NSScriptCommand, _ msg: String) -> Any? {
        cmd.scriptErrorNumber = -10000
        cmd.scriptErrorString = msg
        return nil
    }

    /// Run `code` in the page and finish the command with its result (the command waits without blocking the app).
    static func page(_ cmd: NSScriptCommand, _ code: String, _ convert: @escaping (Any?) -> Any?) -> Any? {
        guard let wv = webView() else { return fail(cmd, "SpinList's window is not open.") }
        cmd.suspendExecution()
        wv.evaluateJavaScript(code) { r, e in
            if let e = e {
                cmd.scriptErrorNumber = -10000
                cmd.scriptErrorString = "SpinList could not do that: \(e.localizedDescription)"
                cmd.resumeExecution(withResult: nil)
                return
            }
            if let s = r as? String, s.hasPrefix("error:") {
                cmd.scriptErrorNumber = -10000
                cmd.scriptErrorString = String(s.dropFirst(6))
                cmd.resumeExecution(withResult: nil)
                return
            }
            cmd.resumeExecution(withResult: convert(r))
        }
        return nil
    }

    static func jsString(_ s: String) -> String {
        let d = (try? JSONSerialization.data(withJSONObject: [s])) ?? Data("[\"\"]".utf8)
        let a = String(data: d, encoding: .utf8) ?? "[\"\"]"
        return String(a.dropFirst().dropLast())          // the JSON string literal inside [ ]
    }
}

@objc(SLSearchCommand) final class SLSearchCommand: NSScriptCommand {
    override func performDefaultImplementation() -> Any? {
        let q = (directParameter as? String) ?? ""
        return SLScript.page(self, "window.spinlistScript ? window.spinlistScript.search(\(SLScript.jsString(q))) : 'error:SpinList is still starting.'") {
            ($0 as? NSNumber)?.intValue ?? 0
        }
    }
}

@objc(SLOpenTrackCommand) final class SLOpenTrackCommand: NSScriptCommand {
    override func performDefaultImplementation() -> Any? {
        guard let q = directParameter as? String, !q.isEmpty else { return SLScript.fail(self, "Say which track to open.") }
        return SLScript.page(self, "window.spinlistScript ? window.spinlistScript.openTrack(\(SLScript.jsString(q))) : 'error:SpinList is still starting.'") {
            $0 as? String ?? ""
        }
    }
}

@objc(SLAnalyzeCommand) final class SLAnalyzeCommand: NSScriptCommand {
    override func performDefaultImplementation() -> Any? {
        let q = (directParameter as? String) ?? ""
        let again = (evaluatedArguments?["again"] as? Bool) ?? false
        guard let r = SLScript.post("script/analyze", ["match": q, "again": again]) else { return SLScript.fail(self, "SpinList's engine did not answer.") }
        if let e = r["error"] as? String { return SLScript.fail(self, e) }
        return (r["queued"] as? NSNumber)?.intValue ?? 0
    }
}

@objc(SLExportPlaylistCommand) final class SLExportPlaylistCommand: NSScriptCommand {
    override func performDefaultImplementation() -> Any? {
        guard let name = directParameter as? String, !name.isEmpty else { return SLScript.fail(self, "Say which playlist to export.") }
        guard let drive = evaluatedArguments?["drive"] as? String, !drive.isEmpty else { return SLScript.fail(self, "Say which drive: export playlist \"\(name)\" to \"DRIVE\".") }
        guard let r = SLScript.post("script/export", ["playlist": name, "drive": drive]) else { return SLScript.fail(self, "SpinList's engine did not answer.") }
        if let e = r["error"] as? String { return SLScript.fail(self, e) }
        return r["message"] as? String ?? "started"
    }
}
