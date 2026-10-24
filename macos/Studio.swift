import AppKit
import WebKit

final class StudioDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var timer: Timer?
    let local = URL(string: "http://127.0.0.1:8890")!

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        makeMenu()
        let config = WKWebViewConfiguration()
        config.preferences.javaScriptCanOpenWindowsAutomatically = true
        webView = WKWebView(frame: .zero, configuration: config)
        webView.uiDelegate = self
        webView.navigationDelegate = self
        webView.setValue(false, forKey: "drawsBackground")
        webView.isInspectable = true
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1420, height: 900),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Oryvia Video Studio"
        window.minSize = NSSize(width: 900, height: 650)
        window.backgroundColor = NSColor(calibratedRed: 0.043, green: 0.047, blue: 0.063, alpha: 1)
        window.contentView = webView
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        startBackendIfNeeded()
        var attempts = 0
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] t in
            guard let self = self else { return }
            attempts += 1
            URLSession.shared.dataTask(with: self.local.appendingPathComponent("api/config")) { _, response, _ in
                if (response as? HTTPURLResponse)?.statusCode == 200 {
                    DispatchQueue.main.async {
                        t.invalidate()
                        self.webView.load(URLRequest(url: self.local))
                    }
                }
            }.resume()
            if attempts > 90 {
                t.invalidate()
                self.webView.loadHTMLString("<html><body style='background:#101218;color:white;font:18px system-ui;padding:40px'><h1>Studio-Backend nicht erreichbar</h1><p>Bitte erneut öffnen. Logs: ~/Library/Application Support/OryviaVideoStudio</p></body></html>", baseURL: nil)
            }
        }
        webView.loadHTMLString("<html><body style='background:#101218;color:#eee;font:18px system-ui;padding:40px'><h1>Oryvia Video Studio</h1><p>Lokales Studio wird gestartet …</p></body></html>", baseURL: nil)
    }

    func startBackendIfNeeded() {
        URLSession.shared.dataTask(with: local.appendingPathComponent("api/config")) { _, response, _ in
            if (response as? HTTPURLResponse)?.statusCode == 200 { return }
            let root = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Projects/oryvia-video-studio")
            let support = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/OryviaVideoStudio")
            try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
            let logURL = support.appendingPathComponent("backend.stdout.log")
            if !FileManager.default.fileExists(atPath: logURL.path) { FileManager.default.createFile(atPath: logURL.path, contents: nil) }
            let output = try? FileHandle(forWritingTo: logURL)
            output?.seekToEndOfFile()
            let p = Process()
            p.executableURL = root.appendingPathComponent(".venv/bin/python")
            p.arguments = [root.appendingPathComponent("backend/server.py").path]
            p.currentDirectoryURL = root
            p.environment = ProcessInfo.processInfo.environment.merging(["PATH":"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "PYTHONUNBUFFERED":"1"]) { _, n in n }
            p.standardOutput = output ?? FileHandle.nullDevice
            p.standardError = output ?? FileHandle.nullDevice
            do { try p.run() } catch { NSLog("Studio backend: \(error)") }
        }.resume()
    }

    func makeMenu() {
        let bar = NSMenu()
        let appItem = NSMenuItem(); bar.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(withTitle: "Über Oryvia Video Studio", action: #selector(about), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Oryvia Video Studio beenden", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let editItem = NSMenuItem();bar.addItem(editItem)
        let edit = NSMenu(title: "Bearbeiten");editItem.submenu = edit
        edit.addItem(withTitle: "Widerrufen", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Ausschneiden", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Kopieren", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Einsetzen", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Alles auswählen", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let viewItem = NSMenuItem();bar.addItem(viewItem)
        let view = NSMenu(title: "Darstellung");viewItem.submenu = view
        view.addItem(withTitle: "Neu laden", action: #selector(reload), keyEquivalent: "r")
        view.addItem(withTitle: "Videoordner öffnen", action: #selector(openOutput), keyEquivalent: "o")
        view.addItem(withTitle: "Modelle, Lizenzen und Grenzen", action: #selector(help), keyEquivalent: "?")
        NSApp.mainMenu = bar
    }

    @objc func reload() { webView.reload() }
    @objc func openOutput() {
        NSWorkspace.shared.open(FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Movies/Oryvia Video Studio"))
    }
    @objc func help() { NSWorkspace.shared.open(local.appendingPathComponent("static/help.html")) }
    @objc func about() {
        let a = NSAlert();a.messageText = "Oryvia Video Studio 1.0"
        a.informativeText = "Lokale KI-Videogenerierung für Apple Silicon. Swift/AppKit-Fenster mit lokaler Weboberfläche. Modelle von Lightricks, Wan und optional MiniMax. Keine Gleichwertigkeitsgarantie zu Seedance. Schließen des Fensters beendet laufende Render nicht."
        a.runModal()
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel();panel.canChooseDirectories = false;panel.canChooseFiles = true
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.urls : nil) }
    }
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert();alert.messageText = "Oryvia Video Studio";alert.informativeText = message
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let u = navigationAction.request.url { NSWorkspace.shared.open(u) }
        return nil
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.cancel);return }
        if url.scheme == "about" || (url.host == "127.0.0.1" && url.port == 8890) {
            decisionHandler(.allow)
        } else {
            if navigationAction.navigationType == .linkActivated { NSWorkspace.shared.open(url) }
            decisionHandler(.cancel)
        }
    }
}
let app = NSApplication.shared
let delegate = StudioDelegate()
app.delegate = delegate
app.run()
