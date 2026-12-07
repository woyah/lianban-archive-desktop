import AppKit
import WebKit

@MainActor
final class ArchiveApplication: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    private let backend = NativeBackend()
    private var session: BackendSession?
    private var mainWindow: NSWindow!
    private var mainWebView: WKWebView!
    private var windows: [NSWindow: WKWebView] = [:]
    private var downloads: [ObjectIdentifier: WKDownload] = [:]
    private var loadingView: NSStackView!
    private var loadingLabel: NSTextField!
    private var retryButton: NSButton!
    private var initializing = false
    private var terminating = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        if let url = Bundle.main.url(forResource: "AppIcon", withExtension: "icns"), let icon = NSImage(contentsOf: url) { NSApp.applicationIconImage = icon }
        installMenus()
        let pair = makeWindow(configuration: WKWebViewConfiguration(), primary: true)
        mainWindow = pair.0; mainWebView = pair.1
        installLoadingView()
        mainWindow.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        startBackend()
    }
    private func makeWindow(configuration: WKWebViewConfiguration, primary: Bool) -> (NSWindow, WKWebView) {
        let visible = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 1000)
        let frame = NSRect(x: 0, y: 0, width: min(1440, visible.width), height: min(1000, visible.height))
        let window = NSWindow(contentRect: frame, styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "连板档案"; window.minSize = NSSize(width: 800, height: 600); window.isReleasedWhenClosed = false; window.delegate = self
        window.tabbingMode = .preferred; if primary { window.setFrameAutosaveName("ArchiveMainWindow") }; window.center()
        let view = WKWebView(frame: window.contentView!.bounds, configuration: configuration)
        view.autoresizingMask = [.width, .height]; view.navigationDelegate = self; view.uiDelegate = self; view.allowsBackForwardNavigationGestures = true
        window.contentView?.addSubview(view); windows[window] = view
        return (window, view)
    }
    private func installLoadingView() {
        let image = NSImageView(image: NSApp.applicationIconImage); image.translatesAutoresizingMaskIntoConstraints = false
        image.widthAnchor.constraint(equalToConstant: 96).isActive = true; image.heightAnchor.constraint(equalToConstant: 96).isActive = true
        loadingLabel = NSTextField(labelWithString: "正在启动连板档案…"); loadingLabel.font = .systemFont(ofSize: 18, weight: .semibold)
        retryButton = NSButton(title: "重试", target: self, action: #selector(retry)); retryButton.isHidden = true
        loadingView = NSStackView(views: [image, loadingLabel, retryButton]); loadingView.orientation = .vertical; loadingView.spacing = 18; loadingView.translatesAutoresizingMaskIntoConstraints = false
        mainWindow.contentView?.addSubview(loadingView)
        loadingView.centerXAnchor.constraint(equalTo: mainWindow.contentView!.centerXAnchor).isActive = true
        loadingView.centerYAnchor.constraint(equalTo: mainWindow.contentView!.centerYAnchor).isActive = true
    }
    @objc private func retry() { startBackend() }
    private func startBackend() {
        guard !initializing else { return }; initializing = true
        loadingView.isHidden = false; mainWebView.isHidden = true; retryButton.isHidden = true; loadingLabel.stringValue = "正在启动连板档案…"
        backend.start { result in DispatchQueue.main.async {
            self.initializing = false
            switch result {
            case .success(let session):
                self.session = session
                if self.terminating { self.finishTermination(); return }
                self.loadingView.isHidden = true; self.mainWebView.isHidden = false; self.mainWebView.load(URLRequest(url: session.address))
            case .failure:
                if self.terminating { NSApp.reply(toApplicationShouldTerminate: true); return }
                self.loadingLabel.stringValue = "未能启动，请重试。已有数据已保留。"; self.retryButton.isHidden = false
            }
        }}
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool { mainWindow.makeKeyAndOrderFront(nil); return true }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool { true }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if terminating { return .terminateLater }; terminating = true
        if initializing { return .terminateLater }
        guard session != nil else { return .terminateNow }; finishTermination(); return .terminateLater
    }
    private func finishTermination() {
        guard let session = session else { NSApp.reply(toApplicationShouldTerminate: true); return }
        backend.stop(session) { DispatchQueue.main.async { NSApp.reply(toApplicationShouldTerminate: true) } }
    }
    func windowWillClose(_ notification: Notification) { if let window = notification.object as? NSWindow, window != mainWindow { windows.removeValue(forKey: window) } }
    private var activeWebView: WKWebView { windows[NSApp.keyWindow ?? mainWindow] ?? mainWebView }
    private func installMenus() {
        let bar = NSMenu(); NSApp.mainMenu = bar
        let appItem = NSMenuItem(); bar.addItem(appItem); let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(withTitle: "关于连板档案", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator()); appMenu.addItem(withTitle: "隐藏连板档案", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(.separator()); appMenu.addItem(withTitle: "退出连板档案", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let editItem = NSMenuItem(); bar.addItem(editItem); let edit = NSMenu(title: "编辑"); editItem.submenu = edit
        for (title, action, key) in [("撤销", "undo:", "z"), ("剪切", "cut:", "x"), ("复制", "copy:", "c"), ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a")] { edit.addItem(withTitle: title, action: Selector(action), keyEquivalent: key) }
        let viewItem = NSMenuItem(); bar.addItem(viewItem); let view = NSMenu(title: "显示"); viewItem.submenu = view
        let reload = view.addItem(withTitle: "重新载入", action: #selector(reloadPage), keyEquivalent: "r"); reload.target = self
        let back = view.addItem(withTitle: "后退", action: #selector(goBack), keyEquivalent: "["); back.target = self
        let forward = view.addItem(withTitle: "前进", action: #selector(goForward), keyEquivalent: "]"); forward.target = self
        let windowItem = NSMenuItem(); bar.addItem(windowItem); let window = NSMenu(title: "窗口"); windowItem.submenu = window; NSApp.windowsMenu = window
        window.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        window.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        window.addItem(withTitle: "缩放", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
    }
    @objc private func reloadPage() { activeWebView.reload() }
    @objc private func goBack() { if activeWebView.canGoBack { activeWebView.goBack() } }
    @objc private func goForward() { if activeWebView.canGoForward { activeWebView.goForward() } }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url, let session = session else { decisionHandler(.cancel); return }
        switch NativePolicy.destination(url, base: session.address) {
        case .internalPage: decisionHandler(navigationAction.shouldPerformDownload ? .download : .allow)
        case .externalLink:
            if navigationAction.navigationType == .linkActivated || navigationAction.targetFrame == nil { NSWorkspace.shared.open(url) }
            decisionHandler(.cancel)
        case .blocked: decisionHandler(.cancel)
        }
    }
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = navigationAction.request.url, let session = session else { return nil }
        switch NativePolicy.destination(url, base: session.address) {
        case .internalPage:
            let pair = makeWindow(configuration: configuration, primary: false); pair.0.makeKeyAndOrderFront(nil); return pair.1
        case .externalLink: NSWorkspace.shared.open(url); return nil
        case .blocked: return nil
        }
    }
    func webViewDidClose(_ webView: WKWebView) { windows.first(where: { $0.value === webView })?.key.close() }
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert(); alert.messageText = "连板档案"; alert.informativeText = message; alert.addButton(withTitle: "确定")
        alert.beginSheetModal(for: webView.window ?? mainWindow) { _ in completionHandler() }
    }
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert(); alert.messageText = "连板档案"; alert.informativeText = message; alert.addButton(withTitle: "确定"); alert.addButton(withTitle: "取消")
        alert.beginSheetModal(for: webView.window ?? mainWindow) { completionHandler($0 == .alertFirstButtonReturn) }
    }
    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let field = NSTextField(string: defaultText ?? ""); field.frame = NSRect(x: 0, y: 0, width: 320, height: 24)
        let alert = NSAlert(); alert.messageText = "连板档案"; alert.informativeText = prompt; alert.accessoryView = field; alert.addButton(withTitle: "确定"); alert.addButton(withTitle: "取消")
        alert.beginSheetModal(for: webView.window ?? mainWindow) { completionHandler($0 == .alertFirstButtonReturn ? field.stringValue : nil) }
    }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel(); panel.allowsMultipleSelection = parameters.allowsMultipleSelection; panel.canChooseDirectories = parameters.allowsDirectories; panel.canChooseFiles = true
        panel.beginSheetModal(for: webView.window ?? mainWindow) { completionHandler($0 == .OK ? panel.urls : nil) }
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) { decisionHandler(navigationResponse.canShowMIMEType ? .allow : .download) }
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { retainDownload(download) }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { retainDownload(download) }
    private func retainDownload(_ download: WKDownload) { downloads[ObjectIdentifier(download)] = download; download.delegate = self }
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel(); panel.nameFieldStringValue = (suggestedFilename as NSString).lastPathComponent
        panel.beginSheetModal(for: NSApp.keyWindow ?? mainWindow) { completionHandler($0 == .OK ? panel.url : nil) }
    }
    func downloadDidFinish(_ download: WKDownload) { downloads.removeValue(forKey: ObjectIdentifier(download)) }
    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) { downloads.removeValue(forKey: ObjectIdentifier(download)) }
}
