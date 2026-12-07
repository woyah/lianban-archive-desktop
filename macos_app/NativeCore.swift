import Foundation

enum NavigationDestination: Equatable { case internalPage, externalLink, blocked }
enum NativePolicy {
    static func destination(_ url: URL, base: URL) -> NavigationDestination {
        if url.absoluteString == "about:blank" { return .internalPage }
        if url.scheme == "blob" {
            guard let inner = URL(string: String(url.absoluteString.dropFirst(5))) else { return .blocked }
            return sameOrigin(inner, base) ? .internalPage : .blocked
        }
        if sameOrigin(url, base) { return .internalPage }
        if url.scheme == "mailto" { return .externalLink }
        if ["http", "https"].contains(url.scheme ?? ""), let host = url.host,
           !["localhost", "127.0.0.1", "::1"].contains(host) { return .externalLink }
        return .blocked
    }
    private static func sameOrigin(_ url: URL, _ base: URL) -> Bool {
        url.scheme == base.scheme && url.host == base.host && url.port == base.port
    }
    static func sameInstance(_ left: [String: Any], _ right: [String: Any]) -> Bool {
        guard let project = left["project_key"] as? String, !project.isEmpty,
              let instance = left["instance_id"] as? String, !instance.isEmpty,
              let pid = left["pid"] as? Int, pid > 0 else { return false }
        return project == right["project_key"] as? String && instance == right["instance_id"] as? String && pid == right["pid"] as? Int
    }
}

struct BackendSession {
    let address: URL
    let root: URL
    let identity: [String: Any]
    init(_ value: [String: Any]) throws {
        let base = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/LianbanArchive/versions").standardizedFileURL
        guard let raw = value["address"] as? String, let url = URL(string: raw),
              url.scheme == "http", url.host == "127.0.0.1", let port = url.port, (1...65535).contains(port),
              let path = value["root"] as? String else { throw CocoaError(.fileReadCorruptFile) }
        let root = URL(fileURLWithPath: path).standardizedFileURL.resolvingSymlinksInPath()
        guard root.path.hasPrefix(base.path + "/"), root.lastPathComponent == "lianban-archive-desktop",
              NativePolicy.sameInstance(value, value) else { throw CocoaError(.fileReadCorruptFile) }
        self.address = url; self.root = root; self.identity = value
    }
}

final class NativeBackend {
    func start(completion: @escaping (Result<BackendSession, Error>) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                guard let script = Bundle.main.url(forResource: "bootstrap", withExtension: "sh") else { throw CocoaError(.fileNoSuchFile) }
                let task = Process(), output = Pipe(), errors = Pipe()
                task.executableURL = URL(fileURLWithPath: "/bin/bash"); task.arguments = [script.path]
                var environment = ProcessInfo.processInfo.environment
                for key in ["PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX"] { environment.removeValue(forKey: key) }
                environment["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"; task.environment = environment
                task.standardOutput = output; task.standardError = errors
                try task.run(); let data = output.fileHandleForReading.readDataToEndOfFile(); task.waitUntilExit()
                guard task.terminationStatus == 0, let json = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw CocoaError(.executableRuntimeMismatch) }
                completion(.success(try BackendSession(json)))
            } catch { completion(.failure(error)) }
        }
    }
    func stop(_ session: BackendSession, completion: @escaping () -> Void) {
        let file = session.root.appendingPathComponent("data/desktop-session.json")
        guard let data = try? Data(contentsOf: file), let record = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              NativePolicy.sameInstance(session.identity, record), let token = record["token"] as? String else { completion(); return }
        var status = URLRequest(url: session.address.appendingPathComponent("__desktop__/status")); status.timeoutInterval = 4
        URLSession.shared.dataTask(with: status) { data, _, _ in
            guard let data = data, let current = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
                  NativePolicy.sameInstance(session.identity, current) else { completion(); return }
            var request = URLRequest(url: session.address.appendingPathComponent("__desktop__/shutdown")); request.httpMethod = "POST"; request.httpBody = Data("{}".utf8); request.timeoutInterval = 5
            request.setValue(token, forHTTPHeaderField: "X-Desktop-Token"); request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            URLSession.shared.dataTask(with: request) { _, _, _ in completion() }.resume()
        }.resume()
    }
}
