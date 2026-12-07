import Foundation

func check(_ condition: @autoclosure () -> Bool, _ message: String) {
    if !condition() { fputs("FAIL: \(message)\n", stderr); exit(1) }
}
let base = URL(string: "http://127.0.0.1:8766")!
for address in ["http://127.0.0.1:8766/", "http://127.0.0.1:8766/?code=600001", "blob:http://127.0.0.1:8766/abc", "about:blank"] {
    check(NativePolicy.destination(URL(string: address)!, base: base) == .internalPage, "local app pages and exports stay in the native window: \(address)")
}
for address in ["https://github.com/x107108/lianban-archive-desktop", "mailto:example@example.com"] {
    check(NativePolicy.destination(URL(string: address)!, base: base) == .externalLink, "explicit external links remain available: \(address)")
}
for address in ["file:///etc/passwd", "javascript:alert(1)", "http://127.0.0.1:9999/", "http://localhost:8766/", "blob:https://example.com/abc"] {
    check(NativePolicy.destination(URL(string: address)!, base: base) == .blocked, "other local services and unsafe schemes are blocked: \(address)")
}
let own: [String: Any] = ["project_key": "project-a", "instance_id": "instance-a", "pid": 42]
check(NativePolicy.sameInstance(own, own), "the app can stop its own backend")
for other: [String: Any] in [[:], ["project_key":"project-b","instance_id":"instance-a","pid":42], ["project_key":"project-a","instance_id":"instance-b","pid":42], ["project_key":"project-a","instance_id":"instance-a","pid":43]] {
    check(!NativePolicy.sameInstance(own, other), "quitting cannot stop another app or a replacement process")
}
print("Native policy tests passed: in-app navigation, safe external links, downloads and backend ownership.")
