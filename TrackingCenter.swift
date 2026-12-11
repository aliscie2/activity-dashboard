// Activity Dashboard (until 10 Dec 2026 "Tracking Center", still its name in files and in the system): ONE menu-bar item for the status pages, the agents and the model usage.
// All data comes from center.py beside the app; this file only draws it.
import AppKit
import Network
import SwiftUI

// MARK: - Data (the JSON that center.py prints)

struct Snapshot: Decodable {
    struct Primary: Decodable, Identifiable { let key, title, path, tip: String; let badge: Int; var id: String { key } }   // path: a file or a link
    struct Other: Decodable, Identifiable { let title, path, tip: String; var id: String { path } }
    struct Pages: Decodable { let primary: [Primary]; let others: [Other] }
    // A task sent out to a person. status: "reopened", "open" or "done", shown as the dot's colour; says: the same in words;
    // path and anchor: the status page at this task's item
    struct TaskRow: Decodable, Identifiable { let id, title, scope, to, status, says, path, anchor, tip: String }
    struct Tasks: Decodable { let label: String; let rows: [TaskRow]; let tip: String }
    struct Check: Decodable, Identifiable { let id: Int; let title, status, says, tip, words, result, writer, until: String; let by: [String] }   // a task of the AI's own checklist. status: "waiting", "doing", "todo", "done" or "later" (until: what it waits for); by: the models that work or worked on it; writer: the model that wrote the result, or empty
    struct Checks: Decodable { let label: String; let rows: [Check] }
    // what: heads the row (what a chat is on; a helper's task; for a waiting chat, what it asks); name: a chat's session name, small beside it;
    // meta: the dimmer line beneath; hot: a chat stopped at a prompt; sub: a helper, drawn indented under the chat that started it
    struct Agent: Decodable, Identifiable { let id, what, meta, tip: String; let hot: Bool?; let name: String?; let sub: Bool?; let by: [String]? }
    struct Agents: Decodable { let working, waiting, idle, paused: [Agent]; let codex: [Agent]? }   // waiting: only chats that really ask him something
    // left: the share that is left, 0...1, or nothing without a reading; level: "ok", "low" or "critical"; stale: an older reading, shown grey;
    // sub: the dimmer line beneath the row (who shares the limit, when it was read, when it resets), may be empty
    struct Row: Decodable, Identifiable { let key, name, text, level, sub, tip: String; let left: Double?; let stale: Bool; var id: String { key } }
    struct Usage: Decodable { let rows: [Row]; let read: Double }   // read: when the newest reading was taken
    var pages: Pages?, tasks: Tasks?, checks: Checks?, agents: Agents?   // nothing: that part could not be read this time
    var usage: Usage
    let errors: [String], demo: Bool, at: String

    // What waits for him. It heads the popover, and its rows are not shown again below.
    var asks: [Agent] { agents?.waiting ?? [] }
    var mine: [Check] { (checks?.rows ?? []).filter { $0.status == "waiting" } }
    var returned: [TaskRow] { (tasks?.rows ?? []).filter { $0.status == "reopened" } }
    var needs: Int { asks.count + mine.count + returned.count }
}

let folder: URL = { let b = Bundle.main.bundleURL; return b.pathExtension == "app" ? b.deletingLastPathComponent() : b }()
let script = folder.appendingPathComponent("center.py").path

// Background callers only. A temporary output file avoids pipe/descendant deadlocks.
func run(_ executable: String, _ args: [String], timeout: Double) -> String? {
    let process = Process(), ended = DispatchSemaphore(value: 0)
    let output = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    guard FileManager.default.createFile(atPath: output.path, contents: nil),
          let file = try? FileHandle(forWritingTo: output) else { return nil }
    defer { try? file.close(); try? FileManager.default.removeItem(at: output) }
    process.executableURL = URL(fileURLWithPath: executable); process.arguments = args
    process.standardOutput = file; process.standardError = FileHandle.standardError
    process.terminationHandler = { _ in ended.signal() }
    do { try process.run() } catch { return nil }
    if ended.wait(timeout: .now() + timeout) == .timedOut {
        process.terminate()
        if ended.wait(timeout: .now() + 1) == .timedOut { kill(process.processIdentifier, SIGKILL) }
        return nil
    }
    guard process.terminationStatus == 0 else { return nil }
    return try? String(contentsOf: output, encoding: .utf8)
}

func read(_ args: [String] = []) -> Snapshot? {
    run("/usr/bin/python3", [script] + args, timeout: 90).flatMap { try? JSONDecoder().decode(Snapshot.self, from: Data($0.utf8)) }
}

@MainActor final class Store: ObservableObject {
    @Published var snap: Snapshot?
    @Published var failed = false
    @Published var tasksOpen = false   // the list of tasks is folded away until he opens it, and stays as he left it
    @Published var laterOpen = false  // the tasks on hold
    @Published var checksOpen = false  // the same for the whole list of current tasks
    var changed: () -> Void = {}
    enum Check { case none, busy, ok, same, failed }
    @Published var check = Check.none   // what the Refresh button says
    @Published var shown: Int? { didSet { if shown != nil { asking = [] } } }   // the current task whose result is open
    @Published var asking: [Int] = []   // the done tasks he is being asked about: take them off the list?
    @Published var notRemoved = false   // that did not work
    private var loading = false, again = false
    var before = 0.0   // before: the newest reading there was when he clicked Refresh

    func refresh(byHand: Bool = false, anew: Bool = false) {
        if byHand { check = .busy; before = snap?.usage.read ?? 0 }
        guard !loading else { again = again || byHand || anew; return }   // one that began before the click may miss what is new: run once more after it
        loading = true
        DispatchQueue.global(qos: .utility).async {
            let snap = read()
            DispatchQueue.main.async { self.finish(snap) }
        }
    }

    func finish(_ new: Snapshot?) {
        loading = false
        if var new {   // a part that could not be read stays as it was
            new.pages = new.pages ?? snap?.pages; new.tasks = new.tasks ?? snap?.tasks; new.checks = new.checks ?? snap?.checks; new.agents = new.agents ?? snap?.agents
            snap = new
            let rows = new.checks?.rows ?? []   // a task that left the list: its open result closes (or no other could be opened), and the question forgets it
            if let open = shown, !rows.contains(where: { $0.id == open }) { shown = nil }
            if !asking.isEmpty { asking = asking.filter { id in rows.contains { $0.id == id } } }
        } else { snap?.usage = .init(rows: [], read: 0) }   // but never the limits: they may be another account's by now
        failed = new == nil
        changed()
        if again { again = false; refresh() }
        else if check == .busy {
            check = new?.usage.rows.isEmpty != false ? .failed : new!.usage.read > before ? .ok : .same
            DispatchQueue.main.asyncAfter(deadline: .now() + 4) { if self.check != .busy { self.check = .none } }
        }
    }

    func remove() {
        let ids = asking.map(String.init).joined(separator: ",")
        DispatchQueue.global().async {
            let done = run("/usr/bin/python3", [folder.appendingPathComponent("checklist.py").path, "clear-done", "--ids", ids], timeout: 20) != nil
            DispatchQueue.main.async { self.notRemoved = !done; if done { self.asking = []; self.refresh(anew: true) } }
        }
    }
}

enum Act { case open(String, String), quit }

// MARK: - Internet: is it there, and how much is moving

// When the internet counts as gone. Short drops change nothing: no network for 4 seconds, or two failed checks in a row.
struct Link {
    private var down: Double?, fails = 0
    mutating func path(_ ok: Bool, _ now: Double) {
        if !ok { if down == nil { down = now } }
        else { if offline(now) { fails = 2 }; down = nil }   // the network is back: the internet only once a check got through
    }
    mutating func check(_ ok: Bool) { fails = ok ? 0 : fails + 1 }
    var hasNetwork: Bool { down == nil }
    var delay: Double { fails == 0 ? 30 : min(60, 5 * pow(2, Double(min(fails, 9) - 1))) }   // until the next check: 5, 10, 20, 40 seconds, then every minute
    func offline(_ now: Double) -> Bool { fails >= 2 || down.map { now - $0 >= 4 } ?? false }
}

// Bytes in and out so far, per network port (Wi-Fi, cable and a phone on a cable are all en0, en1...; a VPN runs over one of them, so it is not counted twice).
func traffic() -> [String: (in: UInt32, out: UInt32)] {
    var list: UnsafeMutablePointer<ifaddrs>?, sums: [String: (in: UInt32, out: UInt32)] = [:]
    guard getifaddrs(&list) == 0 else { return [:] }
    defer { freeifaddrs(list) }
    for port in sequence(first: list, next: { $0?.pointee.ifa_next }) {
        guard let p = port?.pointee, p.ifa_addr?.pointee.sa_family == UInt8(AF_LINK), let data = p.ifa_data else { continue }
        let name = String(cString: p.ifa_name)
        if name.hasPrefix("en") { let d = data.assumingMemoryBound(to: if_data.self).pointee; sums[name] = (d.ifi_ibytes, d.ifi_obytes) }
    }
    return sums
}

// The counters start over at 4 GB; a jump too big to be real is a port that was set up anew.
func grown(_ now: UInt32, _ before: UInt32) -> Double { let d = now &- before; return d > 1 << 30 ? 0 : Double(d) }

func short(_ bytes: Double) -> String {   // four characters at most: 0K, 80K, 1.2M, 12M
    if bytes < 999_500 { return "\(Int((bytes / 1000).rounded()))K" }
    return bytes < 9_950_000 ? String(format: "%.1fM", bytes / 1e6) : "\(Int((bytes / 1e6).rounded()))M"
}

@MainActor final class Net: NSObject, URLSessionTaskDelegate {
    var changed: () -> Void = {}
    private(set) var down = "0K", up = "0K", offline = false
    private let monitor = NWPathMonitor(), fake = ProcessInfo.processInfo.environment["TC_OFFLINE"] != nil   // fake: for pictures of the red state
    private var link = Link(), last = traffic(), lastTime = ProcessInfo.processInfo.systemUptime, nextCheck = 0.0, checking = false
    private lazy var session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForResource = 10; c.requestCachePolicy = .reloadIgnoringLocalCacheData
        return URLSession(configuration: c, delegate: self, delegateQueue: .main)
    }()

    func start() {
        monitor.pathUpdateHandler = { [weak self] path in
            MainActor.assumeIsolated {
                guard let self else { return }
                self.link.path(path.status == .satisfied, ProcessInfo.processInfo.systemUptime); self.nextCheck = 0; self.tick()
            }
        }
        monitor.start(queue: .main)
        let timer = Timer(timeInterval: 2, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.tick() } }
        RunLoop.main.add(timer, forMode: .common)
    }

    private func tick() {
        let now = ProcessInfo.processInfo.systemUptime, before = (down, up, offline)
        if now - lastTime >= 10 {   // the numbers move every ten seconds; whether there is internet is looked at every time
            let new = traffic(), seconds = now - lastTime
            var sum = (0.0, 0.0)
            for (name, n) in new { if let o = last[name] { sum.0 += grown(n.in, o.in); sum.1 += grown(n.out, o.out) } }
            (down, up, last, lastTime) = (short(sum.0 / seconds), short(sum.1 / seconds), new, now)
        }
        offline = fake || link.offline(now)
        if before != (down, up, offline) { changed() }
        if link.hasNetwork, !checking, now >= nextCheck { check() }
    }

    // One tiny page (about half a kilobyte) every 30 seconds: Wi-Fi without internet does not answer, a hotel's sign-in page answers something else.
    private func check() {
        checking = true
        Task {
            let ok = await Net.answers(session, URL(string: "http://captive.apple.com/hotspot-detect.html")!)
            checking = false; link.check(ok); nextCheck = ProcessInfo.processInfo.systemUptime + link.delay; tick()
        }
    }

    // Reads 2000 bytes at the most and then cuts the connection: what is on its way by then (a few MB on a very fast line) is all that is lost.
    nonisolated static func answers(_ session: URLSession, _ url: URL) async -> Bool {
        guard let (bytes, _) = try? await session.bytes(from: url) else { return false }
        defer { bytes.task.cancel() }
        var page = [UInt8]()
        do { for try await byte in bytes { page.append(byte); if page.count >= 2000 { break } } } catch { return false }
        return String(decoding: page, as: UTF8.self).contains("Success")
    }

    // a sign-in page is not followed, so it costs no data
    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
}

@MainActor func selftest() {
    var l = Link()
    precondition(!l.offline(0)); l.path(false, 10); precondition(!l.offline(13.9) && l.offline(14) && !l.hasNetwork)   // a brief drop shows nothing
    l.path(false, 12); precondition(l.offline(14))                                                                    // a second report does not start the 4 seconds anew
    l.path(true, 20); precondition(l.offline(20) && l.hasNetwork); l.check(true); precondition(!l.offline(20))         // back only after a check got through
    l.path(false, 30); l.path(true, 32); precondition(!l.offline(40))
    l.check(false); precondition(!l.offline(40)); l.check(false); precondition(l.offline(40)); l.check(true); precondition(!l.offline(40))   // Wi-Fi without internet
    precondition([0, 499, 80_000, 999_499, 999_500, 1_240_000, 9_949_000, 9_950_000, 120e6].map(short) == ["0K", "0K", "80K", "999K", "1.0M", "1.2M", "9.9M", "10M", "120M"])
    precondition(grown(500, 200) == 300 && grown(100, UInt32.max - 99) == 200 && grown(10, 2_000_000_000) == 0)
    precondition(!traffic().isEmpty)
    var b = Link(), delays: [Double] = []
    for _ in 1...12 { b.check(false); delays.append(b.delay) }
    precondition(delays.prefix(6) == [5, 10, 20, 40, 60, 60] && delays.last == 60); b.check(true); precondition(b.delay == 30)
    // a refresh that fails keeps everything but the limits, and the button does not say it went well
    let store = Store(), sample = read(["--demo", "busy"])!
    store.finish(sample); store.check = .busy; store.finish(nil)
    precondition(store.snap!.usage.rows.isEmpty && store.snap!.agents!.working.count == 6 && store.failed && store.check == .failed)
    store.check = .busy; store.finish(sample); precondition(store.snap!.usage.rows.count == 3 && store.check == .ok)   // a new reading came
    store.before = sample.usage.read; store.check = .busy; store.finish(sample); precondition(store.check == .same)            // none came: it must not say so
    var none = sample; none.usage = .init(rows: [], read: 0); none.agents = nil; store.check = .busy; store.finish(none); precondition(store.check == .failed && store.snap!.agents!.working.count == 6)   // the script ran, the limits could not be read
    precondition(sample.needs == 4 && sample.asks.count == 2 && sample.mine.count == 1 && sample.returned.count == 1)
    // an open result whose task has left the list closes, or no other task could be opened; the question forgets tasks that are gone
    store.shown = 0; store.finish(sample); precondition(store.shown == 0)
    store.shown = 99; store.finish(sample); precondition(store.shown == nil)
    store.asking = [0, 6, 99]; store.finish(sample); precondition(store.asking == [0, 6])
    precondition(sample.checks!.rows.first { $0.id == 0 }!.writer == "sonnet" && sample.checks!.rows.first { $0.id == 1 }!.writer.isEmpty)
    // links in a result: https only, written out
    let text = linked("https://a.b/c, http://a.b www.a.b file:///etc mail@a.b <b>x</b>")
    precondition(text.runs.compactMap { $0.link?.absoluteString } == ["https://a.b/c"] && String(text.characters).hasSuffix("<b>x</b>"))
    print("app selftest ok")
}

// MARK: - Colours. All of them are fixed here, so the popover looks the same over any desktop picture.
// Amber only means that something needs him or that little is left; red: no internet, a limit reached, new issues. The words say the same.

enum Ink {
    static func dyn(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(nsColor: NSColor(name: nil) { appearance in
            let hex = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light
            return NSColor(srgbRed: CGFloat((hex >> 16) & 255) / 255, green: CGFloat((hex >> 8) & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: 1)
        })
    }
    static let surface = dyn(0xf6f6f6, 0x242424)
    static let text = dyn(0x1d1d1f, 0xf0f0f0)
    static let soft = dyn(0x666666, 0xa6a6a6)   // second-level text, 5:1 or better on the surface
    static let line = dyn(0xdedede, 0x3b3b3b)
    static let waiting = dyn(0xe08a00, 0xfbb315)
    static let critical = dyn(0xdc3c3d, 0xeb6263)
    static let criticalText = dyn(0xc42b2b, 0xf07a7b)   // red words: 5:1 or better on the surface, which the red of the marks is not
    static let badgeText = dyn(0x8a4b00, 0xffc56b)
}

// MARK: - Views

struct Pill: ButtonStyle {
    var filled = true, row = false   // row: a whole row of a list that can be clicked, as tall as its words
    func makeBody(configuration: Configuration) -> some View { Face(configuration: configuration, filled: filled, row: row) }
    struct Face: View {
        let configuration: Configuration, filled: Bool, row: Bool
        @State private var hover = false
        @Environment(\.isEnabled) private var enabled
        var body: some View {
            configuration.label
                .font(.system(size: 12.5, weight: .medium))
                .opacity(enabled ? 1 : 0.4)
                .padding(.horizontal, 10).padding(.vertical, row ? 4 : 0).frame(height: row ? nil : 28)
                .background(RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(Ink.text.opacity(configuration.isPressed ? 0.17 : hover && enabled ? 0.11 : filled ? 0.06 : 0)))
                .contentShape(Rectangle())
                .onHover { hover = $0 }
        }
    }
}

struct Caption: View {   // the small heading over a part: it says what the part is
    let text: String
    var body: some View { Text(text).font(.system(size: 12, weight: .semibold)).foregroundStyle(Ink.soft).accessibilityAddTraits(.isHeader) }
}

struct Warn: View {   // a state is never shown by colour alone: an icon plus plain words
    let text: String
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 4) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Ink.soft)
            Text(text).fixedSize(horizontal: false, vertical: true)
        }
    }
}

extension View {
    // A list that scrolls, and says so, once it is taller than its limit. inset: where the rows' words start, for the hint beneath them.
    func fitted(_ limit: CGFloat, inset: CGFloat = 0) -> some View {
        ViewThatFits(in: .vertical) {
            self
            VStack(alignment: .leading, spacing: 6) {
                ScrollView { self }
                Text("Scroll for more").font(.system(size: 11)).foregroundStyle(Ink.soft).padding(.leading, inset)
            }
        }
        .frame(maxHeight: limit).fixedSize(horizontal: false, vertical: true)
    }
}

struct Line: View {   // one row of any list: a sign, the words, a dimmer line beneath, and something at the end
    var icon = "", colour = Ink.soft
    let title: Text
    var dim = false, sub: Text? = nil, end = ""
    let tip: String, spoken: String
    var action: (() -> Void)? = nil
    var body: some View {
        if let action {
            Button(action: action) { words }.buttonStyle(Pill(filled: false, row: true)).help(tip).accessibilityLabel(spoken)
                .focusable(interactions: .edit).onKeyPress(keys: [.return, .space]) { _ in action(); return .handled }   // reached with Tab also where the system's keyboard navigation is off
        } else {
            words.padding(.horizontal, 10).padding(.vertical, 4).help(tip).accessibilityElement(children: .ignore).accessibilityLabel(spoken)
        }
    }
    var words: some View {
        HStack(alignment: .firstTextBaseline, spacing: 7) {
            if !icon.isEmpty { Image(systemName: icon).font(.system(size: 10.5)).foregroundStyle(colour).frame(width: 13) }
            VStack(alignment: .leading, spacing: 1) {
                title.font(.system(size: 13)).lineLimit(4).foregroundStyle(dim ? Ink.soft : Ink.text)
                sub?.font(.system(size: 11.5)).lineLimit(2).foregroundStyle(Ink.soft)
            }
            .multilineTextAlignment(.leading).monospacedDigit().fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 10)
            Text(end).font(.system(size: 11.5)).foregroundStyle(Ink.soft).fixedSize()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// A text with its web addresses made into links: only https ones that are written out in full. Nothing else in it is ever acted on.
func linked(_ text: String) -> AttributedString {
    var out = AttributedString(text)
    let finder = try? NSDataDetector(types: NSTextCheckingResult.CheckingType.link.rawValue)
    for match in finder?.matches(in: text, range: NSRange(text.startIndex..., in: text)) ?? [] {
        guard let url = match.url, url.scheme == "https", let place = Range(match.range, in: text), text[place].hasPrefix("https://"), let range = Range(match.range, in: out) else { continue }
        out[range].link = url
    }
    return out
}

// A current task in full: its result, and what he asked for. It lies over the popover's own content: a second popover on top of
// the first can close it.
struct TaskCard: View {
    static let look: [String: (String, Color)] = ["waiting": ("exclamationmark.circle.fill", Ink.waiting), "doing": ("circle.lefthalf.filled", Ink.soft),
                                                  "todo": ("circle", Ink.soft), "later": ("clock", Ink.soft), "done": ("checkmark.circle.fill", Ink.soft)]
    let row: Snapshot.Check, close: () -> Void
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                (Text(row.title) + Tag.text(row.by, scheme)).font(.system(size: 14, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
                    .accessibilityLabel(row.title + Tag.words(row.by)).accessibilityAddTraits(.isHeader)
                Spacer(minLength: 10)
                Button(action: close) { Image(systemName: "xmark").font(.system(size: 11, weight: .semibold)).foregroundStyle(Ink.soft).frame(width: 18, height: 18).contentShape(Rectangle()) }
                    .buttonStyle(.plain).keyboardShortcut(.cancelAction).help("Close").accessibilityLabel("Close")
            }
            HStack(spacing: 5) {
                Image(systemName: TaskCard.look[row.status]?.0 ?? "circle").font(.system(size: 10.5)).foregroundStyle(TaskCard.look[row.status]?.1 ?? Ink.soft).accessibilityHidden(true)
                Text(row.until.isEmpty ? row.says : "\(row.says) · waits for: \(row.until)").font(.system(size: 12)).foregroundStyle(row.status == "waiting" ? Ink.badgeText : Ink.soft)
            }
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 5) {
                    Caption(text: "Result")
                    if !row.writer.isEmpty {   // whose words the summary is
                        (Text("· Summary by") + Tag.text([row.writer], scheme)).font(.system(size: 12)).foregroundStyle(Ink.soft).accessibilityLabel("Summary by \(row.writer.capitalized)")
                    }
                }
                if row.result.isEmpty { Text(row.status == "done" ? "No summary was saved" : "No result yet").font(.system(size: 13)).foregroundStyle(Ink.soft) } else { words(Text(linked(row.result))) }
                Caption(text: "Your words").padding(.top, 8)
                words(Text(verbatim: row.words))
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .fitted(380)
        }
        .padding(14).frame(width: 396).foregroundStyle(Ink.text)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Ink.surface).stroke(Ink.line).shadow(color: .black.opacity(0.35), radius: 12, y: 4))
        .environment(\.openURL, OpenURLAction { $0.scheme == "https" ? .systemAction : .discarded })
    }
    func words(_ text: Text) -> some View { text.font(.system(size: 13)).lineSpacing(2).textSelection(.enabled).fixedSize(horizontal: false, vertical: true) }
}

// The small coloured tag of a model. One fixed colour each, none of them one that means a state; the name is always in it.
enum Tag {
    static let colours: [String: (light: (UInt32, UInt32), dark: (UInt32, UInt32))] = [   // the ground, the name
        "opus": ((0xefeaf8, 0x5b3f94), (0x352f44, 0xc9bce6)), "astra": ((0xe7eef8, 0x33578f), (0x2b3544, 0xb3c8e6)),
        "fable": ((0xe3f0ee, 0x2a5f59), (0x273a3a, 0xa6cfca)), "sonnet": ((0xf6eaf2, 0x7d3f6e), (0x41303c, 0xe0bcd4))]
    static func words(_ by: [String]) -> String { by.isEmpty ? "" : ", by " + by.map(\.capitalized).joined(separator: " and ") }
    static func text(_ by: [String], _ scheme: ColorScheme, lead: String = " ") -> Text {   // goes on at the end of a line of words and wraps with them
        by.reduce(Text("")) { $0 + Text(lead) + Text(Image(nsImage: picture($1, dark: scheme == .dark))).baselineOffset(-3) }
    }
    static func picture(_ name: String, dark: Bool) -> NSImage {
        func colour(_ hex: UInt32) -> NSColor { NSColor(srgbRed: CGFloat(hex >> 16) / 255, green: CGFloat((hex >> 8) & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: 1) }
        let pair = colours[name].map { dark ? $0.dark : $0.light } ?? (dark ? (0x444444, 0xf0f0f0) : (0xdddddd, 0x222222))
        let word = NSAttributedString(string: name.capitalized, attributes: [.font: NSFont.systemFont(ofSize: 9.5, weight: .semibold), .foregroundColor: colour(pair.1)])
        let size = NSSize(width: ceil(word.size().width) + 10, height: 14)
        let image = NSImage(size: size, flipped: false) { r in
            colour(pair.0).setFill(); NSBezierPath(roundedRect: r, xRadius: 4, yRadius: 4).fill()
            word.draw(at: NSPoint(x: 5, y: (r.height - word.size().height) / 2)); return true
        }
        image.accessibilityDescription = name.capitalized
        return image
    }
}

struct Bar: View {   // how much is left: the filled part of a pale track
    let left: Double, color: Color
    var body: some View {
        Capsule().fill(color.opacity(0.3)).frame(minWidth: 60).frame(height: 6)
            .overlay(alignment: .leading) {
                GeometryReader { geo in
                    if left > 0 { Capsule().fill(color).frame(width: max(6, min(1, left) * geo.size.width)) }   // a last sliver stays visible
                }
            }
    }
}

struct UsageView: View {   // one row per limit: a name, a bar for what is left, one short sentence; beneath it one dimmer line
    let usage: Snapshot.Usage, check: Store.Check
    let refresh: () -> Void
    var said: (String, String) {
        switch check {
        case .none: ("arrow.clockwise", "Refresh")
        case .busy: ("hourglass", "Checking…")
        case .ok: ("checkmark", "New reading")
        case .same: ("equal", "No new reading")
        case .failed: ("exclamationmark.triangle", "Could not be read")
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Caption(text: "Allowance remaining")
                Spacer()
                Button(action: refresh) {
                    HStack(spacing: 4) {
                        Image(systemName: said.0).font(.system(size: 9.5, weight: .semibold)).accessibilityHidden(true)
                        Text(said.1)
                    }
                    .font(.system(size: 11)).foregroundStyle(Ink.soft).contentShape(Rectangle())
                }
                .buttonStyle(.plain).disabled(check == .busy)
                .help("Reads the Claude and Codex limits again, as they are saved on this Mac.\nAfter signing in with another account: type /usage in a Claude Code chat, or start a Codex run, then click.")
            }
            if usage.rows.isEmpty { Text("Not available: the last update failed").font(.system(size: 13)).foregroundStyle(Ink.soft) }
            ForEach(usage.rows) { row in
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 12) {
                        column(\.name) { Text(row.name) }
                        Bar(left: row.left ?? 0, color: color(row)).accessibilityHidden(true)   // the sentence says the same
                        column(\.text) { Text(row.text).foregroundStyle(row.stale ? Ink.soft : Ink.text) }
                    }
                    .font(.system(size: 13))
                    if !row.sub.isEmpty {
                        Text(row.sub).font(.system(size: 11)).foregroundStyle(Ink.soft).monospacedDigit().fixedSize(horizontal: false, vertical: true)
                    }
                }
                .help(row.tip)
            }
        }
    }
    // One cell of a row, as wide as the widest of its column: the same words of every row lie hidden under it, so the bars line up.
    // (No Grid: a line that spans its columns and may wrap changed the columns' widths while the grid measured it.)
    func column(_ words: KeyPath<Snapshot.Row, String>, @ViewBuilder _ cell: () -> some View) -> some View {
        ZStack(alignment: .leading) {
            ForEach(usage.rows) { Text($0[keyPath: words]).hidden() }
            cell()
        }
        .monospacedDigit().fixedSize()
    }
    // amber or red by how much is left; grey while there is enough, for an older reading and for none
    func color(_ row: Snapshot.Row) -> Color {
        row.stale || row.level == "ok" || row.left == nil ? Ink.soft.opacity(0.6) : row.left == 0 ? Ink.critical : Ink.waiting
    }
}

struct CenterView: View {
    @ObservedObject var store: Store
    let act: (Act) -> Void
    @Environment(\.colorScheme) private var scheme
    @AccessibilityFocusState private var spoken: Int?   // the current task VoiceOver is on; -1: the open result
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let snap = store.snap {
                parts(snap).padding(14).frame(maxWidth: .infinity, alignment: .leading)
                    .fitted((NSScreen.main?.visibleFrame.height ?? 800) - 120, inset: 14)   // one scroll for all of it, once it is taller than the screen
                Rectangle().fill(Ink.line).frame(height: 1)
            } else {
                Text(store.failed ? "No data: the helper script center.py failed. Its message is in ~/Library/Logs/tracking-center.log." : "Reading…")
                    .font(.system(size: 13)).foregroundStyle(Ink.soft).fixedSize(horizontal: false, vertical: true).padding([.horizontal, .top], 14)
            }
            bottom(store.snap?.pages).padding(14)
        }
        .frame(width: 420).frame(minHeight: store.shown == nil ? 0 : 520, alignment: .top)   // an open result has room also over a short list
        .foregroundStyle(Ink.text)
        .accessibilityHidden(store.shown != nil)
        .overlay {
            if let row = store.snap?.checks?.rows.first(where: { $0.id == store.shown }) {
                ZStack {
                    Color.black.opacity(0.45).ignoresSafeArea().onTapGesture { store.shown = nil }.accessibilityHidden(true)
                    TaskCard(row: row) { store.shown = nil }.accessibilityElement(children: .contain).accessibilityAddTraits(.isModal).accessibilityFocused($spoken, equals: -1)
                }
            }
        }
        .onChange(of: store.shown) { old, new in DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { spoken = new == nil ? old : -1 } }   // into the result, and back to its row
        .background(Ink.surface.ignoresSafeArea())   // one flat surface, the popover's arrow included
    }

    func parts(_ snap: Snapshot) -> some View {
        let checks = (snap.checks?.rows ?? []).filter { $0.status != "waiting" && $0.status != "later" }, later = (snap.checks?.rows ?? []).filter { $0.status == "later" }, sent = (snap.tasks?.rows ?? []).filter { $0.status != "reopened" }
        return VStack(alignment: .leading, spacing: 18) {
            if snap.needs > 0 {
                part("Needs you (\(snap.needs))") {
                    ForEach(snap.asks) { agent($0, $0.hot == true ? "exclamationmark.circle.fill" : "questionmark.circle.fill", Ink.waiting, "Needs you: ") }
                    ForEach(snap.mine) { check($0) }
                    ForEach(snap.returned) { task($0) }
                }
            } else {
                Text(snap.agents == nil || snap.checks == nil || snap.tasks == nil ? "Not everything could be read" : "Nothing needs you").font(.system(size: 13)).foregroundStyle(Ink.soft)
            }
            if !checks.isEmpty || !later.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    HStack { Caption(text: snap.checks!.label); Spacer(); bin(checks.filter { $0.status == "done" }.map(\.id)) }
                    if !store.asking.isEmpty { ask }
                    few(checks, $store.checksOpen) { check($0) }.padding(.horizontal, -10)
                    if !later.isEmpty {
                        VStack(alignment: .leading, spacing: 0) {
                            fold("Later · \(later.count)", $store.laterOpen).accessibilityValue(store.laterOpen ? "open" : "folded")
                            if store.laterOpen { ForEach(later) { check($0) } }
                        }.padding(.horizontal, -10)
                    }
                }
            }
            ForEach([("Working now", snap.agents?.working ?? []), ("Astra / Codex", snap.agents?.codex ?? []), ("Idle", snap.agents?.idle ?? []), ("Paused", snap.agents?.paused ?? [])].filter { !$0.1.isEmpty }, id: \.0) { title, rows in
                part(title) { ForEach(rows) { agent($0) } }
            }
            if !sent.isEmpty { part(snap.tasks!.label) { few(sent, $store.tasksOpen) { task($0) } }.help(snap.tasks!.tip) }
            UsageView(usage: snap.usage, check: store.check) { store.refresh(byHand: true) }
            ForEach(snap.errors, id: \.self) { Warn(text: $0).font(.system(size: 11)) }
        }
    }

    func part(_ title: String, @ViewBuilder _ rows: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 4) { Caption(text: title); VStack(alignment: .leading, spacing: 0) { rows() }.padding(.horizontal, -10) }   // a row's words start under the heading
    }

    // The first four rows, and all of them on a click.
    @ViewBuilder func few<T: Identifiable>(_ rows: [T], _ open: Binding<Bool>, @ViewBuilder _ row: @escaping (T) -> some View) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(open.wrappedValue ? rows : Array(rows.prefix(4))) { row($0) }
            if rows.count > 4 { fold(open.wrappedValue ? "Show fewer" : "Show all \(rows.count)", open) }
        }
    }
    func fold(_ title: String, _ open: Binding<Bool>) -> some View {
        Button { open.wrappedValue.toggle() } label: { Text(title).font(.system(size: 12.5)).foregroundStyle(Ink.soft) }.buttonStyle(Pill(filled: false, row: true))
    }

    func check(_ row: Snapshot.Check) -> some View {   // a current task: a click opens what came out of it
        let look = TaskCard.look[row.status] ?? ("circle", Ink.soft)
        return Line(icon: look.0, colour: look.1, title: Text(row.title) + Tag.text(row.by, scheme), dim: row.status == "done" || row.status == "later", sub: row.until.isEmpty ? nil : Text("Waits for: \(row.until)"), tip: row.tip,
                    spoken: "\(row.says): \(row.title)\(Tag.words(row.by))" + (row.until.isEmpty ? "" : ", waits for: \(row.until)")) { if store.shown == nil { store.shown = row.id } }
            .accessibilityHint("Shows the result").accessibilityFocused($spoken, equals: row.id)
    }

    func task(_ row: Snapshot.TaskRow) -> some View {   // a task sent to a person: a click opens the status page at its item
        let back = row.status == "reopened", more = [back ? row.says : "", row.scope].filter { !$0.isEmpty }.joined(separator: " · ")
        return Line(icon: back ? "exclamationmark.triangle.fill" : row.status == "done" ? "checkmark.circle.fill" : "circle", colour: back ? Ink.critical : Ink.soft, title: Text(row.title),
                    dim: row.status == "done", sub: more.isEmpty ? nil : Text(more), end: row.to, tip: row.tip, spoken: "\(row.says): \(row.title), \(row.scope) for \(row.to)") { act(.open(row.path, row.anchor)) }
    }

    func agent(_ row: Snapshot.Agent, _ icon: String = "", _ colour: Color = Ink.soft, _ state: String = "") -> some View {
        let by = row.by ?? [], name = row.name ?? ""
        return Line(icon: icon, colour: colour, title: Text(row.what) + Text(name.isEmpty ? "" : "  " + name).font(.system(size: 11)).foregroundColor(Ink.soft),
                    sub: Tag.text(by, scheme, lead: "") + Text((by.isEmpty ? "" : " ") + row.meta), tip: row.tip,
                    spoken: state + [row.sub == true ? "helper" : "", row.what, name, by.map(\.capitalized).joined(separator: ", "), row.meta].filter { !$0.isEmpty }.joined(separator: ", "))
            .padding(.leading, row.sub == true ? 14 : 0)
    }

    @ViewBuilder func bin(_ done: [Int]) -> some View {
        if !done.isEmpty {
            Button { store.notRemoved = false; store.asking = store.asking.isEmpty ? done : [] } label: {
                Image(systemName: "trash").font(.system(size: 11)).foregroundStyle(Ink.soft).frame(width: 18, height: 14).contentShape(Rectangle())
            }
            .buttonStyle(.plain).help("Remove done tasks").accessibilityLabel("Remove done tasks")
        }
    }
    var ask: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Remove \(store.asking.count) done task\(store.asking.count == 1 ? "" : "s") from the list?").font(.system(size: 13))
            if store.notRemoved { Warn(text: "That did not work. Nothing was removed.").font(.system(size: 11.5)) }
            HStack(spacing: 6) {
                Button("Cancel") { store.asking = [] }.buttonStyle(Pill()).keyboardShortcut(.defaultAction)
                    .background { Button("") { store.asking = [] }.keyboardShortcut(.cancelAction).buttonStyle(.plain).opacity(0).accessibilityHidden(true) }   // Esc too
                Button("Remove") { store.remove() }.buttonStyle(Pill())
            }
        }
        .padding(10).frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(Ink.line))
    }

    func bottom(_ pages: Snapshot.Pages?) -> some View {   // always in sight: the reports, and when all this was read
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                ForEach(pages?.primary ?? []) { page in
                    Button { act(.open(page.path, "")) } label: {
                        HStack(spacing: 6) {
                            Text(page.title)
                            if page.badge > 0 {
                                Text("\(page.badge)").font(.system(size: 10.5, weight: .semibold)).monospacedDigit()
                                    .foregroundStyle(Ink.badgeText).padding(.horizontal, 5).padding(.vertical, 1.5)
                                    .background(Capsule().fill(Ink.waiting.opacity(0.22)))
                            }
                        }
                        .fixedSize()
                    }
                    .buttonStyle(Pill()).help(page.tip)
                }
            }
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                if let others = pages?.others, !others.isEmpty {
                    Menu {   // a real menu: it opens over the popover, so the popover keeps its height and no row is cut
                        ForEach(others) { page in Button(page.title) { act(.open(page.path, "")) } }   // hover text: see menuRow
                    } label: {
                        HStack(spacing: 4) {
                            Text("Other pages")
                            Image(systemName: "chevron.down").font(.system(size: 8, weight: .bold)).accessibilityHidden(true)   // or a screen reader hears a second menu, "Go Down"
                        }
                    }
                    .menuStyle(.button).buttonStyle(.plain).fixedSize()
                }
                Spacer()
                if store.failed { Warn(text: "Last update failed" + (store.snap.map { " · showing \($0.at)" } ?? "")) }
                else { Text(store.snap?.demo == true ? "Sample data" : store.snap.map { "Last checked \($0.at)" } ?? "") }
                Button("Quit") { act(.quit) }.buttonStyle(.plain).help("Quit Activity Dashboard").accessibilityLabel("Quit Activity Dashboard")
            }
            .font(.system(size: 11)).foregroundStyle(Ink.soft)
        }
    }
}

// MARK: - Pictures of the view, drawn off screen (no window is shown, nothing is clicked)

@MainActor func picture(_ view: some View, dark: Bool) -> Data? {
    let host = NSHostingView(rootView: view.environment(\.colorScheme, dark ? .dark : .light))
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 420, height: 100), styleMask: [.borderless], backing: .buffered, defer: false)
    window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua); window.contentView = host
    let size = host.fittingSize
    window.setContentSize(size); host.layoutSubtreeIfNeeded()
    RunLoop.current.run(until: Date().addingTimeInterval(0.3))
    guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2), pixelsHigh: Int(size.height * 2), bitsPerSample: 8,
                                     samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return nil }
    rep.size = size
    host.cacheDisplay(in: host.bounds, to: rep)
    return rep.representation(using: .png, properties: [:])
}

// The menu-bar item, four times enlarged: glyph and caption drawn the way a light and a dark menu bar tint them.
@MainActor func itemPicture(_ cases: [(Snapshot?, Bool, Bool)]) -> Data? {
    let cell = NSSize(width: 100, height: 24), size = NSSize(width: cell.width * CGFloat(cases.count), height: cell.height * 2)
    guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * 4), pixelsHigh: Int(size.height * 4), bitsPerSample: 8,
                                     samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return nil }
    rep.size = size
    NSGraphicsContext.saveGraphicsState(); NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    for (row, ink) in [NSColor.white, NSColor.black].enumerated() {
        NSColor(white: row == 0 ? 0.17 : 0.93, alpha: 1).setFill()
        NSRect(x: 0, y: CGFloat(row) * cell.height, width: size.width, height: cell.height).fill()
        for (column, (snap, failed, offline)) in cases.enumerated() {
            let x = CGFloat(column) * cell.width + 10, y = CGFloat(row) * cell.height + 4, glyph = offline ? AppDelegate.glyph() : AppDelegate.sign(column == 0 ? "999K" : "1.2M", column == 0 ? "0K" : "80K")
            NSImage(size: glyph.size, flipped: false) { r in glyph.draw(in: r); ink.set(); r.fill(using: .sourceIn); return true }
                .draw(in: NSRect(x: x, y: y - (glyph.size.height - 16) / 2, width: glyph.size.width, height: glyph.size.height))
            let text = NSMutableAttributedString(attributedString: AppDelegate.caption(snap, failed: failed, offline: offline))
            text.enumerateAttribute(.foregroundColor, in: NSRange(location: 0, length: text.length)) { colour, range, _ in
                if colour == nil { text.addAttribute(.foregroundColor, value: ink, range: range) }
            }
            text.draw(at: NSPoint(x: x + glyph.size.width, y: y))
        }
    }
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])
}

@MainActor func shots(to directory: String) {
    _ = NSApplication.shared
    let live = read(), busy = read(["--demo", "busy"]), many = read(["--demo", "many"])
    var cases: [(String, Snapshot?)] = [("real", live), ("demo-busy", busy), ("demo-many", many), ("demo-none", read(["--demo", "none"])), ("no-data", nil),
                                        ("demo-refreshing", busy), ("task-result-long", busy), ("task-result-empty", busy), ("demo-remove", busy), ("demo-remove-failed", busy), ("demo-update-failed", busy), ("demo-tasks", busy), ("demo-many-tasks", many)]   // a name that ends in "-tasks": drawn with the tasks unfolded
    cases.append(("real-tasks", live))
    let item = itemPicture([(busy, false, false), (live, false, false), (live, false, true), (busy, false, true), (read(["--demo", "none"]), false, false), (nil, false, false), (live, true, false), (nil, true, true)])
    do { try item?.write(to: URL(fileURLWithPath: directory + "/menu-bar-item.png")); print("wrote \(directory)/menu-bar-item.png") } catch { print("FAILED menu-bar-item.png: \(error)") }
    for (name, snap) in cases {
        for dark in [false, true] {
            let store = Store(); store.snap = snap; store.failed = snap == nil; store.tasksOpen = name.hasSuffix("-tasks"); store.checksOpen = store.tasksOpen; store.laterOpen = store.tasksOpen; if name == "demo-refreshing" { store.check = .busy }
            if name == "task-result-long" { store.shown = 0 }; if name == "task-result-empty" { store.shown = 2 }
            if name == "demo-remove" { store.asking = [0, 6] }; if name == "demo-remove-failed" { store.asking = [0, 6]; store.notRemoved = true }; if name == "demo-update-failed" { store.finish(nil); store.check = .failed }
            let file = "\(directory)/\(name)-\(dark ? "dark" : "light").png"
            do { try picture(CenterView(store: store) { _ in }, dark: dark)?.write(to: URL(fileURLWithPath: file)); print("wrote \(file)") }
            catch { print("FAILED \(file): \(error)") }
        }
    }
}

// MARK: - The menu-bar item and its popover

@MainActor final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    let store = Store(), net = Net(), popover = NSPopover()
    var closing = Date.distantPast
    let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)

    func applicationDidFinishLaunching(_ notification: Notification) {
        let host = NSHostingController(rootView: CenterView(store: store) { [weak self] in self?.handle($0) })
        host.sizingOptions = [.preferredContentSize]
        popover.contentViewController = host; popover.behavior = .transient; popover.delegate = self
        popover.hasFullSizeContent = true   // lets the view's own surface colour reach into the arrow
        item.button?.imagePosition = .imageLeading
        item.button?.target = self; item.button?.action = #selector(toggle)
        store.changed = { [weak self] in self?.title() }
        for name in [NSMenu.didAddItemNotification, NSMenu.didChangeItemNotification] {
            NotificationCenter.default.addObserver(self, selector: #selector(menuRow), name: name, object: nil)
        }
        net.changed = { [weak self] in self?.title() }
        title(); store.refresh(); net.start()
        let timer = Timer(timeInterval: 30, repeats: true) { [weak self] _ in DispatchQueue.main.async { self?.store.refresh() } }
        RunLoop.main.add(timer, forMode: .common)
        if let directory = ProcessInfo.processInfo.environment["TC_SHOW_ONCE"] { showOnce(notes: directory) }
    }

    // A check with no click and no keyboard focus: shows the popover by itself after four seconds, turns it to the other
    // appearance (dark by day) two seconds later and unfolds the tasks with that, then quits. Four times a second it writes what the popover does into
    // <folder>/timeline.txt; each line starts with the two window numbers, so that both can be photographed by number.
    func showOnce(notes directory: String) {
        // macOS draws a menu-bar item in a small window of its own (since macOS 26 one of Control Center's): found by its place.
        func itemWindow() -> Int {
            guard let frame = item.button?.window?.frame, let top = NSScreen.screens.first?.frame.maxY else { return 0 }
            let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] ?? []
            return list.first { w in
                guard let bounds = w[kCGWindowBounds as String] as? NSDictionary, let r = CGRect(dictionaryRepresentation: bounds) else { return false }
                return abs(r.minX - frame.minX) <= 3 && r.width == frame.width && r.minY == top - frame.maxY
            }?[kCGWindowNumber as String] as? Int ?? 0
        }
        let start = Date(); var log = "", ticks = 0
        func tick() {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { [self] in
                let t = Date().timeIntervalSince(start), window = popover.contentViewController?.view.window
                ticks += 1   // the two steps go by count, not by the clock: a tick takes a little over its quarter second, and a time window can be missed
                if ticks == 16, let button = item.button { popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY) }
                if ticks == 24 { popover.appearance = NSAppearance(named: NSApp.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? .aqua : .darkAqua); store.tasksOpen = true; store.checksOpen = true; store.refresh(byHand: true) }
                log += "window \(window?.windowNumber ?? 0) itemwindow \(itemWindow()) at \(String(format: "%.2f", t)) shown \(popover.isShown) popover \(window?.frame ?? .zero) item \(item.button?.window?.frame ?? .zero)\n"
                try? log.write(toFile: directory + "/timeline.txt", atomically: true, encoding: .utf8)
                if t < 9 { tick() } else { NSApp.terminate(nil) }
            }
        }
        tick()
    }

    static func glyph() -> NSImage {   // two open rings
        let image = NSImage(size: NSSize(width: 16, height: 16), flipped: false) { _ in
            NSColor.black.setStroke()
            for (radius, turn) in [(6.3, 0.78), (2.9, 0.55)] as [(CGFloat, CGFloat)] {
                let path = NSBezierPath()
                path.appendArc(withCenter: NSPoint(x: 8, y: 8), radius: radius, startAngle: 90, endAngle: 90 - 360 * turn, clockwise: true)
                path.lineWidth = 1.7; path.lineCapStyle = .round; path.stroke()
            }
            return true
        }
        image.isTemplate = true
        return image
    }

    // The two small numbers (what comes in, what goes out), then the rings: one picture that the menu bar tints as a whole. Always the same width.
    static func sign(_ down: String, _ up: String) -> NSImage {
        let image = NSImage(size: NSSize(width: 51, height: 18), flipped: false) { _ in
            let side = NSMutableParagraphStyle(); side.alignment = .right
            for (arrow, text, y) in [("↑", up, 8.5), ("↓", down, -0.5)] as [(String, String, CGFloat)] {
                let look: [NSAttributedString.Key: Any] = [.font: NSFont.monospacedDigitSystemFont(ofSize: 8.5, weight: .medium), .foregroundColor: NSColor.black, .paragraphStyle: side]
                arrow.draw(at: NSPoint(x: 0, y: y), withAttributes: look)
                text.draw(in: NSRect(x: 6, y: y, width: 24, height: 10.5), withAttributes: look)
            }
            glyph().draw(in: NSRect(x: 35, y: 1, width: 16, height: 16))
            return true
        }
        image.isTemplate = true
        return image
    }

    static func noNet() -> NSImage {
        let sign = NSImage(systemSymbolName: "wifi.slash", accessibilityDescription: "No internet")?.withSymbolConfiguration(.init(pointSize: 12, weight: .semibold)) ?? NSImage()
        let image = NSImage(size: NSSize(width: 15, height: 14), flipped: false) { r in sign.draw(in: r); NSColor.systemRed.set(); r.fill(using: .sourceIn); return true }
        image.accessibilityDescription = "No internet"
        return image
    }

    // The words beside the glyph: how many things need him, if any, an amber dot when a chat is stopped at a prompt, "?" when the helper failed.
    // Before them, with no internet, a crossed-out Wi-Fi sign in red, in place of the two small numbers.
    static func caption(_ snap: Snapshot?, failed: Bool, offline: Bool = false) -> NSAttributedString {
        let font = NSFont.monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .regular)
        let text = NSMutableAttributedString(string: snap.map { $0.needs > 0 ? " \($0.needs)" : "" } ?? (failed ? "" : " …"), attributes: [.font: font])
        if snap?.asks.contains(where: { $0.hot == true }) == true {
            text.append(NSAttributedString(string: " ●", attributes: [.font: NSFont.systemFont(ofSize: 8), .foregroundColor: NSColor.systemOrange, .baselineOffset: 2.5]))
        }
        if offline {
            let sign = NSTextAttachment(); sign.image = noNet(); sign.bounds = NSRect(x: 0, y: -2, width: 15, height: 14)
            text.insert(NSAttributedString(attachment: sign), at: 0); text.insert(NSAttributedString(string: " ", attributes: [.font: font]), at: 0)
        }
        if failed { text.append(NSAttributedString(string: " ?", attributes: [.font: font])) }
        return text
    }

    func title() {
        guard let button = item.button else { return }
        button.image = net.offline ? AppDelegate.glyph() : AppDelegate.sign(net.down, net.up)
        button.attributedTitle = AppDelegate.caption(store.snap, failed: store.failed, offline: net.offline)
        guard let snap = store.snap else { tip(store.failed ? "Activity Dashboard: the helper script failed" : "Activity Dashboard"); return }
        tip((snap.needs > 0 ? "\(snap.needs) need\(snap.needs == 1 ? "s" : "") you" : "Nothing needs you") + " · \(snap.agents?.working.filter { !$0.id.hasPrefix("fold-") }.count ?? 0) working")
    }

    // The hover text. It has no numbers of the internet in it: they change every ten seconds, and a hover text that changes closes.
    func tip(_ chats: String) {
        guard let button = item.button else { return }
        let text = chats + (net.offline ? "\nRed sign: no internet. The network is off, or it is on and nothing gets through." :
            "\nSmall numbers: what this Mac is receiving (↓) and sending (↑) now, per second.\nK = thousand bytes, M = million. It is the use of the line, not its top speed.")
        if button.toolTip != text { button.toolTip = text; button.setAccessibilityHelp(text) }
    }

    @objc func toggle() {
        guard let button = item.button else { return }
        if popover.isShown { popover.performClose(nil); return }
        if Date().timeIntervalSince(closing) < 0.5 { return }   // this same click has just closed it; do not open it again
        store.refresh()
        NSApp.activate(ignoringOtherApps: true)   // so a click anywhere else closes the popover
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        popover.contentViewController?.view.window?.makeKey()
    }

    func popoverDidShow(_ notification: Notification) { popover.contentViewController?.view.window?.makeFirstResponder(nil) }   // no ring around the first task until he presses Tab
    func popoverWillClose(_ notification: Notification) { closing = Date(); store.shown = nil; store.asking = [] }

    // SwiftUI does not hand .help on to the rows of a menu, so a row of "Other pages" gets its hover text here, as it is added or named:
    // the full title, the file, the dates.
    // shortcut: this counts on SwiftUI building that menu from NSMenuItems (seen on macOS 26.4); if that ever changes, the rows only
    // lose their hover text: build the menu in AppKit then.
    @objc func menuRow(_ note: Notification) {
        guard let menu = note.object as? NSMenu, let index = note.userInfo?["NSMenuItemIndex"] as? Int, menu.items.indices.contains(index),
              let tip = store.snap?.pages?.others.first(where: { $0.title == menu.items[index].title })?.tip else { return }
        if menu.items[index].toolTip != tip { menu.items[index].toolTip = tip }
    }

    func handle(_ act: Act) {
        switch act {
        case .quit: NSApp.terminate(nil)
        case .open(let path, let anchor):
            popover.performClose(nil)
            DispatchQueue.global().async {   // a page that could not be opened beeps; the reason is in the log
                if run("/usr/bin/python3", [script, "open", path, anchor], timeout: 30) == nil { DispatchQueue.main.async { NSSound.beep() } }
            }
        }
    }
}

if CommandLine.arguments.contains("--selftest") { MainActor.assumeIsolated { selftest() }; exit(0) }
MainActor.assumeIsolated {   // top-level code runs on the main thread
    if let flag = CommandLine.arguments.firstIndex(of: "--shots"), flag + 1 < CommandLine.arguments.count {
        shots(to: CommandLine.arguments[flag + 1])
        exit(0)
    }
    let delegate = AppDelegate()
    NSApplication.shared.delegate = delegate
    NSApplication.shared.setActivationPolicy(.accessory)
    NSApplication.shared.run()
}
