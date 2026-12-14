import Network
import WebKit
import AppKit
import SQLite3

// The desktop companion reads only lifecycle fields, never message or file contents.
final class Activity {
    var db: OpaquePointer?
    var lastTurn = ""
    var mode = "idle"
    var until = Date.distantPast
    init(_ path: String) {
        sqlite3_open_v2(path, &db, SQLITE_OPEN_READONLY, nil)
    }
    deinit { sqlite3_close(db) }
    var chat = "" {
        didSet {
            if oldValue != chat { lastTurn=""; mode="idle"; until = .distantPast; refresh() }
        }
    }
    func refresh() {
        var q: OpaquePointer?
        guard sqlite3_prepare_v2(db, """
            SELECT turn_id,status,steps FROM runs
            WHERE chat_id=? ORDER BY started_at DESC LIMIT 1
            """, -1, &q, nil) == SQLITE_OK else { return }
        defer { sqlite3_finalize(q) }
        sqlite3_bind_text(q,1,chat,-1,unsafeBitCast(-1,to:sqlite3_destructor_type.self))
        guard sqlite3_step(q) == SQLITE_ROW else { return }
        let turn = String(cString: sqlite3_column_text(q,0))
        let state = String(cString: sqlite3_column_text(q,1))
        if state == "running" {
            mode = sqlite3_column_int(q,2) > 0 ? "working" : "thinking"
        } else if state == "waiting" {
            mode = "waiting"
        } else if ["error","rejected","interrupted"].contains(state) && lastTurn == turn && ["thinking","working","waiting"].contains(mode) {
            mode = "blocked"
            until = Date().addingTimeInterval(6)
        } else if lastTurn == turn && ["thinking","working","waiting"].contains(mode) && state == "completed" {
            mode = "done"
            until = Date().addingTimeInterval(2.2)
        } else if Date() > until || lastTurn != turn { mode = "idle" }
        lastTurn = turn
    }
}

final class Surface: WKWebView {
    override func hitTest(_ point: NSPoint) -> NSView? { nil }
}
final class Whale: NSView {
    let activity = Activity(CommandLine.arguments.dropFirst().first ?? NSHomeDirectory() + "/.orca/demo-data/openmuse.db")
    private let surface = Surface(frame: .zero, configuration: WKWebViewConfiguration())
    private var previous = ""
    private let port = Int(CommandLine.arguments.dropFirst(2).first ?? "") ?? 18875
    private var listener: NWListener?
    private var current: NWConnection?
    private var pet: [String:Any] = [:]
    private var chat = "" { didSet { activity.chat=chat } }
    private var liveFace: String?
    private var trial: String?
    private var face: String { trial ?? liveFace ?? activity.mode }
    private var key: String { "ocean.v2.\(port)" }
    private func restore() {
        trial=nil;liveFace=nil
        let data = UserDefaults.standard.dictionary(forKey:key)
        pet = data?["look"] as? [String:Any] ?? ["avatar_id":UserDefaults.standard.string(forKey:"oceanPet") ?? "mini"]
        chat = data?["chat"] as? String ?? ""
        previous = ""
    }
    private func receive(_ connection:NWConnection) {
        connection.receiveMessage { data, _, _, error in
            guard error == nil, let data else {
                if self.current === connection { self.current=nil; self.restore() }
                connection.cancel()
                return
            }
            let packet = try? JSONSerialization.jsonObject(with:data) as? [String:Any]
            if packet?["release"] as? Bool == true, self.current === connection {
                self.current=nil; self.restore()
            }
            if let packet,
               let look = packet["look"] as? [String:Any],
               let chat = packet["chat"] as? String, look["avatar_id"] is String,
               PropertyListSerialization.propertyList(look,isValidFor:.binary) {
                self.current=connection
                self.chat=chat
                self.pet=look
                self.trial=packet["trial"] as? String
                self.liveFace=packet["face"] as? String
                if packet["preview"] as? Bool != true {
                    UserDefaults.standard.set(["chat":chat,"look":look],forKey:self.key)
                }
                self.previous=""
                self.tick()
            }
            self.receive(connection)
        }
    }
    private func listen() {
        restore()
        let params=NWParameters.tcp
        params.requiredLocalEndpoint = .hostPort(host:"127.0.0.1",port:19863)
        let ws=NWProtocolWebSocket.Options()
        ws.autoReplyPing=true
        ws.maximumMessageSize=4096
        ws.setClientRequestHandler(.main) { [port] _,headers in
            let origin=headers.first { $0.name.lowercased()=="origin" }?.value ?? ""
            let allowed=["http://127.0.0.1:\(port)","http://localhost:\(port)"].contains(origin)
            return .init(status:allowed ? .accept : .reject,subprotocol:nil)
        }
        params.defaultProtocolStack.applicationProtocols.insert(ws,at:0)
        listener=try? NWListener(using:params)
        listener?.newConnectionHandler={ [weak self] connection in
            connection.start(queue:.main)
            self?.receive(connection)
        }
        listener?.start(queue:.main)
    }
    @objc func customize() {
        var url=URLComponents(string:"http://127.0.0.1:\(port)/")!
        url.queryItems=[URLQueryItem(name:"appearance",value:chat)]
        NSWorkspace.shared.open(url.url!)
    }
    func start() {
        listen()
        surface.frame = bounds
        surface.autoresizingMask = [.width,.height]
        surface.setValue(false, forKey: "drawsBackground")
        addSubview(surface)
        let url = Bundle.main.resourceURL!.appendingPathComponent("motion/pet.html")
        surface.loadFileURL(url, allowingReadAccessTo:url.deletingLastPathComponent())
    }
    func tick() {
        guard !surface.isLoading, let window else { return }
        let pt = window.mouseLocationOutsideOfEventStream
        let x = pt.x - bounds.midX, y = bounds.midY - pt.y
        let near = hypot(x,y) < 280
        let stamp = face + (near ? "_\(Int(x))_\(Int(y))" : "")
        guard previous != stamp else { return }
        previous = stamp
        let gaze: Any = near ? ["x": tanh(x/90),"y": tanh(y/90)] as Any : NSNull()
        surface.callAsyncJavaScript("window.pose(state, target, pet)",arguments:["pet":pet,"state":face,"target":gaze],in:nil,in:.page) { result in
            if case .failure = result { self.previous = "" }
        }
    }
    var down = NSPoint.zero
    var dragged = false
    override var isFlipped: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func mouseDown(with event:NSEvent) {
        down = NSEvent.mouseLocation
        dragged = false
    }
    override func mouseDragged(with event:NSEvent) {
        let pt = NSEvent.mouseLocation
        if !dragged && hypot(pt.x-down.x,pt.y-down.y)<3 { return }
        dragged = true
        if let window {
            var frame = window.frame
            frame.origin.x += pt.x-down.x
            frame.origin.y += pt.y-down.y
            window.setFrame(frame,display:true)
        }
        down = pt
    }
    override func mouseUp(with event:NSEvent) {
        if dragged { window?.saveFrame(usingName:"ZivoraMini"); return }
        NSWorkspace.shared.open(URL(string:"http://127.0.0.1:\(Int(CommandLine.arguments.dropFirst(2).first ?? "") ?? 18875)/")!)
    }
    override func rightMouseDown(with event:NSEvent) {
        let menu = NSMenu()
        let label = ["sleep":"休息","listening":"聆听","thinking":"思考中","working":"正在执行","waiting":"等待你确认","done":"已完成","blocked":"任务受阻"][face] ?? "待命"
        menu.addItem(withTitle:(trial == nil ? "知意而行 · " : "动作试演 · ")+label,action:nil,keyEquivalent:"")
        menu.addItem(.separator())
        menu.addItem(withTitle:"装扮当前伙伴…",action:#selector(customize),keyEquivalent:"").target=self
        menu.addItem(.separator())
        menu.addItem(withTitle:"退出桌宠",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"")
        NSMenu.popUpContextMenu(menu,with:event,for:self)
    }
}
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let panel = NSPanel(contentRect:NSRect(x:0,y:0,width:126,height:118),styleMask:[.borderless,.nonactivatingPanel],backing:.buffered,defer:false)
panel.isOpaque = false
panel.backgroundColor = .clear
panel.level = .floating
panel.hidesOnDeactivate = false
panel.collectionBehavior = [.canJoinAllSpaces,.fullScreenAuxiliary]
panel.hasShadow = false
panel.title = "Zivora Mini"
let whale = Whale(frame:panel.contentView!.bounds)
panel.contentView = whale
whale.start()
if !panel.setFrameUsingName("ZivoraMini") || !NSScreen.screens.contains(where:{$0.visibleFrame.contains(panel.frame)}) {
    let area = NSScreen.main!.visibleFrame
    panel.setFrameOrigin(NSPoint(x:area.maxX-148,y:area.minY+28))
}
panel.orderFrontRegardless()
whale.activity.refresh()
Timer.scheduledTimer(withTimeInterval:0.45,repeats:true) { _ in whale.activity.refresh() }
Timer.scheduledTimer(withTimeInterval:1/30.0,repeats:true) { _ in whale.tick() }
app.run()
