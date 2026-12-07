import AppKit
@main
struct NativeArchiveApp {
    @MainActor static func main() {
        let application = NSApplication.shared
        let archive = ArchiveApplication()
        application.delegate = archive
        application.run()
    }
}
