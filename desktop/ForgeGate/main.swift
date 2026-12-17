import Cocoa
import WebKit

private struct GateConfiguration: Decodable {
    let url: URL
}

final class ForgeGate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    private let webView = WKWebView(frame: .zero, configuration: WKWebViewConfiguration())
    private var window: NSWindow!
    private var backend: URL?
    private var showError = false
    private var logs: FileHandle?

    func applicationDidFinishLaunching(_ notification: Notification) {
        configureLogging()
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1120, height: 780),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered, defer: false
        )
        window.title = "Forge Command Center"
        window.isReleasedWhenClosed = false
        window.center()
        window.contentView = webView
        webView.navigationDelegate = self
        installMenu()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        if let file = Bundle.main.url(forResource: "gate", withExtension: "json"),
           let data = try? Data(contentsOf: file),
           let config = try? JSONDecoder().decode(GateConfiguration.self, from: data),
           config.url.scheme == "http", config.url.host == "127.0.0.1",
           config.url.port != nil {
            backend = config.url
        }
        reload()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }

    private func installMenu() {
        let menu = NSMenu()
        let item = NSMenuItem()
        let actions = NSMenu(title: "Forge Gate")
        let reload = NSMenuItem(title: "Reload", action: #selector(reload), keyEquivalent: "r")
        reload.target = self
        actions.addItem(reload)
        actions.addItem(.separator())
        actions.addItem(withTitle: "Quit Forge Gate", action: #selector(NSApplication.terminate(_:)),
                        keyEquivalent: "q")
        item.submenu = actions
        menu.addItem(item)
        NSApp.mainMenu = menu
    }

    @objc private func reload() {
        guard let backend else {
            unavailable("Could not read the loopback URL from gate.json")
            return
        }
        showError = false
        // A reload also tries the network when the visible page was loaded before shutdown.
        webView.load(URLRequest(url: backend, cachePolicy: .reloadIgnoringLocalCacheData))
    }

    private func unavailable(_ reason: String) {
        record(reason)
        showError = true
        webView.loadHTMLString("""
        <!doctype html><html lang="en"><meta charset="utf-8">
        <meta name="color-scheme" content="light dark">
        <title>Backend not running</title>
        <body style="font:menu;padding:3rem">
        <h1>Backend not running</h1>
        <p>Start it with <code>forge-web --app</code>.</p>
        <form action="forge-gate://reload"><button type="submit">Reload</button></form>
        </body></html>
        """, baseURL: nil)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else {
            decisionHandler(.cancel)
            return
        }
        if showError && url.scheme == "forge-gate" && url.host == "reload" {
            decisionHandler(.cancel)
            reload()
        } else if url.scheme == backend?.scheme && url.host == backend?.host
                    && url.port == backend?.port {
            if action.targetFrame == nil {
                decisionHandler(.cancel)
                webView.load(action.request)
            } else {
                decisionHandler(.allow)
            }
        } else if showError && url.absoluteString == "about:blank" {
            decisionHandler(.allow)
        } else {
            decisionHandler(.cancel)
            if action.navigationType == .linkActivated && ["http", "https"].contains(url.scheme ?? "") {
                NSWorkspace.shared.open(url)
            }
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        failedNavigation(error)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        failedNavigation(error)
    }

    private func failedNavigation(_ error: Error) {
        let failure = error as NSError
        if !showError && !(failure.domain == NSURLErrorDomain && failure.code == NSURLErrorCancelled) {
            unavailable(failure.localizedDescription)
        }
    }

    private func configureLogging() {
        let manager = FileManager.default
        let folder = manager.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/ForgeGate")
        let path = folder.appendingPathComponent("forge-gate.log")
        try? manager.createDirectory(at: folder, withIntermediateDirectories: true)
        if !manager.fileExists(atPath: path.path) {
            manager.createFile(atPath: path.path, contents: nil)
        }
        logs = try? FileHandle(forWritingTo: path)
        logs?.seekToEndOfFile()
    }

    private func record(_ message: String) {
        logs?.write(Data("\(ISO8601DateFormatter().string(from: Date())) \(message)\n".utf8))
    }
}

let app = NSApplication.shared
let delegate = ForgeGate()
app.setActivationPolicy(.regular)
app.delegate = delegate
app.run()
