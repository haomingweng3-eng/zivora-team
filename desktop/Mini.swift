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
    func refresh() {
        var q: OpaquePointer?
        guard sqlite3_prepare_v2(db, """
            SELECT turn_id,status,steps FROM runs
            ORDER BY (status='running') DESC, (status='waiting') DESC, started_at DESC LIMIT 1
            """, -1, &q, nil) == SQLITE_OK else { return }
        defer { sqlite3_finalize(q) }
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

final class Whale: NSView {
    let activity = Activity(CommandLine.arguments.dropFirst().first ?? NSHomeDirectory() + "/.orca/demo-data/openmuse.db")
    var nextBlink = 2.2
    var blink = -1.0
    var t = 0.0
    var hover = false
    var start = ProcessInfo.processInfo.systemUptime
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
        NSWorkspace.shared.open(URL(string:"http://127.0.0.1:18875/")!)
    }
    override func rightMouseDown(with event:NSEvent) {
        let menu = NSMenu()
        let label = ["thinking":"思考中","working":"正在执行","waiting":"等待你确认","done":"已完成","blocked":"任务受阻"][activity.mode] ?? "待命"
        menu.addItem(withTitle:"Mini · "+label,action:nil,keyEquivalent:"")
        menu.addItem(.separator())
        menu.addItem(withTitle:"退出桌宠",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"")
        NSMenu.popUpContextMenu(menu,with:event,for:self)
    }
    // Smooth changes of pose independently of the phase of the swimming cycle.
    var tilt = 0.0, rise = 0.0, gaze = 0.0, flap = 0.0, effort = 0.0
    var stroke = 0.0, previous = 0.0, focus = 0.0, done = 0.0, waiting = 0.0
    var blocked = 0.0, bounce = 0.0, velocity = 0.0
    var recoil = 0.0, listen = 0.0, attention = 0.0
    var previousMode = "idle"
    var entered = 0.0, celebration = 0.0, glide = 1.0
    var still: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }
    // The eyes lead the skull. The dorsal ridge and tail follow with increasing lag.
    struct Joint {
        var x: Double
        var speed = 0.0
        mutating func approach(_ target: Double, _ rate: Double, _ dt: Double, snap: Bool) {
            if snap { x = target; speed = 0; return }
            let count = max(1, Int(ceil(dt*120)))
            let h = dt/Double(count)
            for _ in 0..<count {
                speed += ((target-x)*rate*rate - 1.66*rate*speed)*h
                x += speed*h
            }
        }
    }
    var eyes = Joint(x:0.84), head = Joint(x:0.84), spine = Joint(x:0.84), tail = Joint(x:0.84)
    var neck = Joint(x:0), hip = Joint(x:0), tip = Joint(x:0)
    var glance = 0.84, glanceAt = 2.0, pitch = 0.0, smile = 0.0
    func steer(_ pointer: NSPoint, dt: Double, age: Double) {
        let distance = hypot(pointer.x,pointer.y)
        let proximity = still ? 0 : min(1,max(0,(275-distance)/150))
        attention = proximity*proximity*(3-2*proximity)
        if t > glanceAt {
            glanceAt = t + Double.random(in:3.2...6.0)
            glance = Double.random(in:0.43...0.97)
        }
        let scan = still ? 0 : sin(age*2.1)
        var target = still ? 0.84 : glance
        if activity.mode == "working" { target = 0.77 + 0.17*scan }
        if activity.mode == "thinking" { target = -0.36 + 0.34*tanh(3*scan) }
        if activity.mode == "waiting" { target = 0.06 + 0.26*scan }
        if activity.mode == "blocked" { target = -0.23 }
        if activity.mode == "done" { target = 0.12 + 0.52*scan*exp(-age*1.5) }
        target += (tanh(pointer.x/76)-target)*attention
        eyes.approach(target,25,dt,snap:still)
        head.approach(eyes.x,16,dt,snap:still)
        spine.approach(head.x,12,dt,snap:still)
        tail.approach(spine.x,10,dt,snap:still)
        let breath = still ? 0 : sin(stroke)
        let power = 4 + effort*glide*15 + celebration*14
        neck.approach(breath*power,21,dt,snap:still)
        hip.approach(neck.x,14,dt,snap:still)
        tip.approach(hip.x,10,dt,snap:still)
        let look = -tanh(pointer.y/62)*attention
        pitch += (look*13 - pitch)*(1-exp(-dt*12))
        smile += (done-smile)*(1-exp(-dt*14))
    }
    func tick() {
        t = ProcessInfo.processInfo.systemUptime - start
        let dt = max(0,min(0.1,t-previous))
        previous = t
        hover = window.map { $0.frame.contains(NSEvent.mouseLocation) } ?? false
        if t > nextBlink {
            blink = t
            nextBlink = t + Double.random(in:3.2...7.8)
        }
        let k = still ? 1 : 1-exp(-dt*8)
        func follow(_ x: inout Double, _ goal:Double) { x += (goal-x)*k }
        let mode = activity.mode
        if previousMode != mode {
            velocity = mode == "done" ? -168 : mode == "blocked" ? 84 : -32
            entered = t
            previousMode = mode
        }
        if still { velocity = 0; bounce = 0 }
        // Integrate in short steps after frame gaps to avoid unstable overshoot.
        let steps = max(1,Int(ceil(dt*120)))
        for _ in 0..<steps {
            velocity -= (135*bounce + 9*velocity)*dt/Double(steps)
            bounce += velocity*dt/Double(steps)
        }
        follow(&blocked,mode == "blocked" ? 1 : 0)
        follow(&focus,mode == "thinking" ? 1 : 0)
        follow(&waiting,mode == "waiting" ? 1 : 0)
        follow(&effort,mode == "working" ? 1 : 0)
        follow(&done,mode == "done" ? 1 : 0)
        let age = max(0,t-entered)
        celebration = still ? 0 : done*exp(-age*2.2)
        recoil = still ? 0 : blocked*7*sin(28*age)*exp(-4*age)
        listen = still ? 0 : waiting*pow(max(0,sin(age*1.9)),4)
        let beat = age.truncatingRemainder(dividingBy:2.8)
        follow(&glide,mode == "working" && beat > 1.16 ? 0.12 : 1)
        stroke += dt*(1.75+5.4*effort*glide+4*celebration)
        let wave = still ? 0 : sin(stroke)
        let lift = still ? 0 : sin(stroke-1.1)
        let look = hover && !still ? 1.0 : 0
        follow(&tilt,12*blocked-18*focus+16*effort-10*waiting-7*look+wave*(2+effort*glide*6+celebration*15))
        follow(&rise,6*blocked-4*listen+lift*(2+effort*glide*3+celebration*6)-look*3)
        follow(&gaze,(8*blocked-13*focus+5*effort-6*waiting)*(1-attention)-3*look)
        follow(&flap,-0.6*blocked+waiting*0.83+listen*0.45+focus*0.24+done*0.6+wave*(0.09+0.55*effort*glide+0.38*celebration))
        let frame = window?.frame ?? .zero
        let mouse = NSEvent.mouseLocation
        steer(NSPoint(x:mouse.x-frame.midX,y:mouse.y-frame.midY),dt:dt,age:age)
        needsDisplay = true
    }
    override func draw(_ dirtyRect:NSRect) {
        let ctx = NSGraphicsContext.current!.cgContext
        let yaw = min(1,max(-1,head.x))
        let side = abs(yaw)
        let rear = min(1,abs(tail.x))
        let bend = (hip.x-tip.x)*2.3
        let sweep = tip.x*1.3 - 32*effort - 12*waiting + bend
        let phase = still ? 0 : sin(stroke)
        ctx.saveGState()
        ctx.translateBy(x:bounds.midX+recoil,y:bounds.midY+rise+bounce)
        let roll = tilt*0.5*yaw + neck.x*0.27 + pitch*0.45*yaw
        ctx.rotate(by:(roll + 8*waiting + 6*listen - 7*blocked) * .pi/180)
        let squash = 1-0.2*blocked-bounce*0.009-0.10*effort+0.017*phase
        ctx.scaleBy(x:0.397*(2-squash),y:0.397*squash)
        ctx.translateBy(x:-130,y:-108)
        let ink = NSColor(calibratedRed:0.22,green:0.25,blue:0.28,alpha:1)
        let ivory = NSColor(calibratedRed:1,green:0.959,blue:0.895,alpha:1)
        let finInk = NSColor(calibratedRed:0.155,green:0.184,blue:0.211,alpha:1)
        // The tail and dorsal fin pass behind the head while turning through front view.
        let cx = 130 + 37*yaw
        let cy = 125 + neck.x*0.28 + pitch*0.27
        let tailX = 130 - 113*tail.x
        let tailY = 171 + sweep*rear + 9*rear
        let peduncle = NSBezierPath()
        peduncle.move(to:.init(x:cx,y:cy-72))
        peduncle.curve(to:.init(x:tailX,y:tailY-6),
            controlPoint1:.init(x:cx-65*tail.x,y:cy-77+hip.x),
            controlPoint2:.init(x:tailX+23*tail.x,y:tailY-56))
        peduncle.curve(to:.init(x:tailX+9*tail.x,y:tailY),
            controlPoint1:.init(x:tailX-4*tail.x,y:tailY+2),
            controlPoint2:.init(x:tailX+2*tail.x,y:tailY+4))
        peduncle.curve(to:.init(x:cx,y:cy+68),
            controlPoint1:.init(x:tailX+45*tail.x,y:tailY-20),
            controlPoint2:.init(x:cx-64*tail.x,y:cy+80+hip.x))
        ink.setFill()
        peduncle.fill()
        let dorsal = NSBezierPath()
        let lean = min(1,max(-1,spine.x))
        let ridge = 130 + 4*lean
        let peak = 130 - 50*lean + hip.x*0.24
        let width = 31 + 12*abs(lean)
        dorsal.move(to:.init(x:ridge-width,y:94))
        dorsal.curve(to:.init(x:peak,y:16+hip.x*0.24),
            controlPoint1:.init(x:ridge-width+11*lean,y:43),
            controlPoint2:.init(x:peak-18+8*lean,y:17+12*lean))
        dorsal.curve(to:.init(x:ridge+width,y:94),
            controlPoint1:.init(x:peak+18+8*lean,y:17-12*lean),
            controlPoint2:.init(x:ridge+width+11*lean,y:43))
        dorsal.close()
        dorsal.fill()
        func flipper(_ x:Double,_ y:Double,_ rotation:Double,_ length:Double) {
            ctx.saveGState()
            ctx.translateBy(x:x,y:y)
            ctx.rotate(by:rotation)
            let fin = NSBezierPath()
            fin.move(to:.init(x:-16,y:0))
            fin.curve(to:.init(x:6,y:length),controlPoint1:.init(x:-24,y:29),controlPoint2:.init(x:-7,y:length+7))
            fin.curve(to:.init(x:15,y:-1),controlPoint1:.init(x:21,y:length-5),controlPoint2:.init(x:26,y:13))
            fin.curve(to:.init(x:-16,y:0),controlPoint1:.init(x:7,y:-14),controlPoint2:.init(x:-9,y:-10))
            finInk.setFill()
            fin.fill()
            ctx.restoreGState()
        }
        func swimFin(_ sign:Double, foreground: Bool = false) {
            let depth = sign*yaw
            let reach = 49 - depth*23
            let hinge = cx + sign*(72-27*side) - 12*yaw
            let angle = 0.84 + flap*0.75 + 0.22*depth - effort*0.31
            let visibility = foreground ? max(0,1-max(0,depth)*2.4) : 1
            guard visibility > 0 else { return }
            ctx.saveGState()
            ctx.translateBy(x:hinge,y:cy+24+hip.x*0.2)
            ctx.scaleBy(x:visibility,y:visibility)
            flipper(0,0,-sign*angle,reach)
            ctx.restoreGState()
        }
        swimFin(-1)
        swimFin(1)
        let rx = 88-6*side
        let ry = 77-3*effort
        let back = NSBezierPath(ovalIn:NSRect(x:cx-rx,y:cy-ry,width:2*rx,height:2*ry))
        ink.setFill()
        back.fill()
        ctx.saveGState()
        back.addClip()
        let belly = NSBezierPath()
        let line = cy+19+pitch*0.46+gaze*0.45
        belly.move(to:.init(x:cx-rx-2,y:line+4-14*yaw))
        belly.curve(to:.init(x:cx+rx+2,y:line+4+14*yaw),
            controlPoint1:.init(x:cx-31,y:line-21-12*yaw),
            controlPoint2:.init(x:cx+31,y:line-21+12*yaw))
        belly.line(to:.init(x:cx+rx+2,y:cy+ry+2))
        belly.line(to:.init(x:cx-rx-2,y:cy+ry+2))
        belly.close()
        ivory.setFill()
        belly.fill()
        let elapsed = t-blink
        let lid = still || elapsed>0.24 ? 1 : max(0.09,1-pow(sin(elapsed * .pi / 0.24),2))
        let dart = still ? 0 : tanh(4*sin(stroke*0.77))*effort*5*(1-attention)
        // Project the two eyes along a shared curved facial surface.
        for sign in [-1.0,1.0] {
            let azimuth = asin(0.67*yaw) + sign*0.315
            let x = cx + 72*sin(azimuth) + (eyes.x-yaw)*10 + dart
            let y = cy-20+gaze+pitch+sign*yaw*2
            ctx.saveGState()
            ctx.translateBy(x:x,y:y)
            ctx.rotate(by:sign*(blocked*0.27-effort*0.38))
            ctx.scaleBy(x:0.45+0.55*cos(azimuth),y:lid)
            let h = (16-14*blocked+waiting*5-effort*8+focus*sign*5)*(1-smile)
            let eye = NSBezierPath()
            let width = 9*smile + 7*blocked
            eye.move(to:NSPoint(x:-width,y:h/2+4*smile))
            eye.curve(to:NSPoint(x:width,y:-h/2+4*smile),
                controlPoint1:NSPoint(x:-width*0.78,y:h/4-11*smile),
                controlPoint2:NSPoint(x:width*0.78,y:-h/4-11*smile))
            eye.lineWidth = 14-7*smile-7*blocked
            eye.lineCapStyle = .round
            NSColor.white.setStroke()
            eye.stroke()
            ctx.restoreGState()
        }
        ctx.restoreGState()
        // Foreshorten the visible root while its outer tip passes behind the body.
        swimFin(-1, foreground:true)
        swimFin(1, foreground:true)
        ctx.restoreGState()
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
if !panel.setFrameUsingName("ZivoraMini") || !NSScreen.screens.contains(where:{$0.visibleFrame.contains(panel.frame)}) {
    let area = NSScreen.main!.visibleFrame
    panel.setFrameOrigin(NSPoint(x:area.maxX-148,y:area.minY+28))
}
panel.orderFrontRegardless()
whale.activity.refresh()
Timer.scheduledTimer(withTimeInterval:0.45,repeats:true) { _ in whale.activity.refresh() }
Timer.scheduledTimer(withTimeInterval:1/60.0,repeats:true) { _ in whale.tick() }
app.run()
