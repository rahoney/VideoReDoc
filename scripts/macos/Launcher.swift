import AppKit
import Darwin

// LaunchServices routes a second Finder double-click to applicationShouldHandleReopen.
final class Launcher: NSObject, NSApplicationDelegate {
    let info = Bundle.main.infoDictionary!
    lazy var root = URL(fileURLWithPath: info["VRDProject"] as! String, isDirectory: true)
    lazy var log = root.appendingPathComponent("logs/gui-server-mac.log")
    let home = URL(string: "http://127.0.0.1:8766/")!
    let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    var server: Process?
    var lock: Int32 = -1
    var starting = false {
        didSet {
            item.button?.title = starting ? "VRD Starting…" : "VRD"
            item.button?.toolTip = starting ? "Starting the VideoReDoc server" : "VideoReDoc"
        }
    }
    var stopping = false
    var suppressInitialBrowser = CommandLine.arguments.contains("--no-browser")

    func applicationDidFinishLaunching(_ notification: Notification) {
        item.button?.title = "VRD"
        let menu = NSMenu()
        for (title, action) in [("Open VideoReDoc", #selector(showWeb)),
                                ("Show Server Log", #selector(showLog)),
                                ("Restart Server", #selector(restart)),
                                ("Quit VideoReDoc", #selector(quit))] {
            let entry = menu.addItem(withTitle: title, action: action, keyEquivalent: "")
            entry.target = self
        }
        item.menu = menu
        let main = NSMenu()
        let entry = NSMenuItem()
        main.addItem(entry)
        let actions = menu.copy() as! NSMenu
        actions.items.last?.keyEquivalent = "q"
        entry.submenu = actions
        NSApp.mainMenu = main
        do {
            try FileManager.default.createDirectory(at: log.deletingLastPathComponent(),
                                                    withIntermediateDirectories: true)
            lock = Darwin.open(root.appendingPathComponent("logs/mac-launch.lock").path,
                               O_CREAT | O_RDWR | O_CLOEXEC, 0o600)
            guard lock >= 0 else { fail("Could not write to the log folder."); return }
            guard flock(lock, LOCK_EX | LOCK_NB) == 0 else { NSApp.terminate(nil); return }
            showWeb()
        } catch { fail(error.localizedDescription) }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showWeb()
        return true
    }

    @objc func showWeb() {
        guard !starting && !stopping else { return }
        if server?.isRunning == false { server = nil }
        starting = true
        poll(until: Date().addingTimeInterval(100))
    }

    func poll(until deadline: Date) {
        var request = URLRequest(url: home.appendingPathComponent("api/health"), timeoutInterval: 1)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: request) { data, response, _ in
            DispatchQueue.main.async {
                guard !self.stopping else { return }
                if let http = response as? HTTPURLResponse {
                    guard http.statusCode == 200, http.url == request.url, let data = data,
                          String(data: data, encoding: .utf8) == self.root.path else {
                        self.fail("Another service is using port 8766."); return
                    }
                    self.starting = false
                    if self.suppressInitialBrowser {
                        self.suppressInitialBrowser = false
                    } else {
                        NSWorkspace.shared.open(self.home)
                    }
                    return
                }
                if self.server == nil {
                    do { try self.launch() }
                    catch { self.fail(error.localizedDescription); return }
                }
                guard self.server?.isRunning == true && Date() < deadline else {
                    self.fail("The server did not start. Check the server log."); return
                }
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { self.poll(until: deadline) }
            }
        }.resume()
    }

    func launch() throws {
        let process = Process()
        process.executableURL = root.appendingPathComponent(".venv/bin/python")
        process.currentDirectoryURL = root
        process.arguments = ["-m", "videoknow", "gui", "--port", "8766"]
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = info["VRDPath"] as? String
        env["PYTHONUNBUFFERED"] = "1"
        process.environment = env
        process.standardInput = FileHandle.nullDevice
        if let size = try? log.resourceValues(forKeys: [.fileSizeKey]).fileSize, size > 1048576 {
            try FileManager.default.moveItem(at: log, to: log.appendingPathExtension(String(Int(Date().timeIntervalSince1970))))
        }
        if !FileManager.default.fileExists(atPath: log.path) {
            FileManager.default.createFile(atPath: log.path, contents: nil)
        }
        let output = try FileHandle(forWritingTo: log)
        output.seekToEndOfFile()
        process.standardOutput = output
        process.standardError = output
        try process.run()
        server = process
    }

    func stopServer() {
        if let child = server, child.isRunning {
            child.terminate()
            child.waitUntilExit()
        }
        server = nil
    }

    func applicationWillTerminate(_ notification: Notification) { stopping = true; stopServer() }
    @objc func quit() { NSApp.terminate(nil) }
    @objc func showLog() { NSWorkspace.shared.activateFileViewerSelecting([log]) }
    @objc func restart() {
        guard !starting else { return }
        stopServer()
        showWeb()
    }

    func fail(_ message: String) {
        starting = false
        let alert = NSAlert()
        alert.messageText = "VideoReDoc"
        alert.informativeText = message + "\n" + log.path
        alert.addButton(withTitle: "Close")
        alert.addButton(withTitle: "Show Server Log")
        NSApp.activate(ignoringOtherApps: true)
        if alert.runModal() == .alertSecondButtonReturn { showLog() }
        quit()
    }
}

let app = NSApplication.shared
let launcher = Launcher()
app.delegate = launcher
app.setActivationPolicy(.regular)
app.run()
