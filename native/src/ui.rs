use crate::{art, commands::mode, engine, scene::*, state::*};
use serde_json::json;
use slint::winit_030::{winit, EventResult, WinitWindowAccessor};
use slint::{Color, ComponentHandle, Image, Model, SharedPixelBuffer, VecModel};
use std::time::{Duration, Instant};
use std::{cell::RefCell, collections::HashMap, rc::Rc};
slint::slint! {
    import { ScrollView } from "std-widgets.slint";
    export struct Detail { left:int, top:int, w:int, h:int, content:string }
    export struct Target {left:int,top:int,w:int,h:int,label:string,index:int}
    export struct Part {
        left:int,top:int,w:int,h:int,ty:int,crop:int,full:int,
        fill:color,edge:color,lower:color,radius:int,
        label:string,size:int,weight:int,center:bool,picture:image,
    }
    export component Preview inherits Window{
        in property <string> caption; title:root.caption; preferred-width:1360px;preferred-height:820px;
        min-width:960px; min-height:580px;
        background:#141f2f;icon:@image-url("../../assets/launcher.png");
        default-font-family:"Segoe UI";default-font-size:14px;
        in property <[Part]> parts;
        in property <Detail> detail;
        changed detail => { detail-view.viewport-y = 0px; }
        in property <[Target]> targets;
        callback accessible-activate(int);
        in property <int> sx;in property <int> sy;in property <int> sw;
        in-out property <string> query;
        in property <bool> hot;
        in property <string> field-label;
        callback pointer(int,int,int,bool,bool);
        callback wheel(int,int,int);
        callback handle(string,bool,bool,bool)->bool;
        callback search(string);
        forward-focus:keys;
        public function find(){field.focus();field.select-all();}
        public function leave(){keys.focus();}
        for part in root.parts: Rectangle{
            x:part.left*1px; y:part.top*1px;width:part.w*1px;height:part.h*1px;
            background:part.ty==0?(part.fill==part.lower?part.fill:@linear-gradient(180deg,part.fill,part.lower)):#0000;
            border-width:part.ty==0&&part.edge!=part.fill?1px:0px;
            border-color:part.edge;border-radius:part.radius*1px;
            if part.ty==1: Text{
                width:parent.width;height:parent.height; text:part.label;
                font-family:part.weight==900?"Arial Black":root.default-font-family;
                font-size:part.size*1px;font-weight:part.weight;color:part.fill;
                horizontal-alignment:part.center?center:left;vertical-alignment:center;
                overflow:elide;
            }
            if part.ty==2: Rectangle{
                width:parent.width;height:parent.height;clip:part.full!=part.h;
                Image{x:0px;y:-part.crop*1px;width:parent.width;height:part.full*1px;source:part.picture;image-fit:fill;}
            }
        }
        for target in root.targets: Rectangle {
            x:target.left*1px;y:target.top*1px;width:target.w*1px;height:target.h*1px;
            accessible-role:button;
            accessible-label:target.label;
            accessible-action-default=>{root.accessible-activate(target.index);}
        }
        keys:=FocusScope{
            key-pressed(e)=>{if root.handle(e.text,e.modifiers.control,e.modifiers.shift,false){return accept;}return reject;}
        }
        ta:=TouchArea{
            mouse-cursor:root.hot?MouseCursor.pointer:MouseCursor.default;
            pointer-event(e)=>{
                if e.button==PointerEventButton.right && e.kind==PointerEventKind.down {keys.focus();root.pointer(3,self.mouse-x/1px,self.mouse-y/1px,false,false);}
                if e.button==PointerEventButton.left {
                    if e.kind==PointerEventKind.down {keys.focus();root.pointer(1,self.mouse-x/1px,self.mouse-y/1px,e.modifiers.control,e.modifiers.shift);}
                    if e.kind==PointerEventKind.up {root.pointer(2,self.mouse-x/1px,self.mouse-y/1px,e.modifiers.control,e.modifiers.shift);}
                }
            }
            scroll-event(e)=>{root.wheel(self.mouse-x/1px,self.mouse-y/1px,e.delta-y/1px);return accept;}
        }
        detail-view := ScrollView {
            visible:root.detail.w>0;
            x:root.detail.left*1px; y:root.detail.top*1px;
            width:root.detail.w*1px; height:root.detail.h*1px;
            horizontal-scrollbar-policy: always-off;
            viewport-width:self.visible-width;
            viewport-height:detail-text.preferred-height;
            detail-text := Text {
                x:0px; y:0px; width:detail-view.visible-width - 16px;
                height:self.preferred-height;
                text:root.detail.content; color:#e8edf3;
                wrap:word-wrap;
            }
        }
        Rectangle{
            visible:root.sw>0;x:root.sx*1px;y:root.sy*1px;width:root.sw*1px;height:31px;
            background:#282b32;border-width:1px;border-color:field.has-focus?#87d5df:#545961;border-radius:3px;
            if root.field-label=="Steam collection link or ID" && root.query=="" && !field.has-focus: Text{
                x:8px;width:parent.width - 16px;height:parent.height;text:root.field-label;
                color:#b2becb;vertical-alignment:center;
            }
            field:=TextInput{
                x:8px;width:parent.width - 16px;height:parent.height;
                color:#edf2f7;text<=>root.query;single-line:true; vertical-alignment:center;
                accessible-label:root.field-label;
                edited=>{root.search(self.text);}
                key-pressed(e)=>{if root.handle(e.text,e.modifiers.control,e.modifiers.shift,true){return accept;}return reject;}
            }
        }
    }
}
struct App {
    lib: State,
    media: Media,

    scene: Scene,
    model: Rc<VecModel<Part>>,
    targets: Rc<VecModel<Target>>,
    images: HashMap<Art, Image>,
}
impl App {
    fn refresh(&mut self, ui: &Preview, w: i32, h: i32) {
        self.media.request(&mut self.lib, w);
        let next = Scene::draw(&mut self.lib, w, h);
        let Rect(x, y, width, _) = next.layout.input;
        let (Rect(left, top, w, h), content) = &next.layout.review_detail;
        ui.set_detail(Detail {
            left: *left,
            top: *top,
            w: *w,
            h: *h,
            content: content.as_str().into(),
        });
        ui.set_field_label(
            match self.lib.modal() {
                "settings" => "Steam collection link or ID",
                "name" | "custom" => "Preset name",
                "review" => "Find mod or setting",
                "saves" => "Find a saved game",
                _ => "Find mods",
            }
            .into(),
        );
        ui.set_sx(x);
        ui.set_sy(y);
        ui.set_sw(width);
        if ui.get_query().as_str() != self.lib.input() {
            ui.set_query(self.lib.input().into())
        }
        let over = next.hit(self.lib.pos.0, self.lib.pos.1);
        ui.set_hot(
            over != Hit::None
                && !(over == Hit::Cmd("dismiss")
                    && self.lib.pages.last().is_some_and(Page::is_menu)),
        );
        // Retain unchanged render items during scroll, including header textures.
        let mut updated = Vec::new();
        for (i, node) in next.nodes.iter().enumerate() {
            if self.scene.nodes.get(i) == Some(node) {
                continue;
            }
            let Rect(left, top, w, h) = node.rect;
            let mut p = Part {
                left,
                top,
                w,
                h,
                ..Default::default()
            };
            let c = |color| {
                Color::from_argb_encoded(if color > 0xffffff {
                    color
                } else {
                    0xff000000 | color
                })
            };
            match &node.kind {
                Kind::Box {
                    fill,
                    edge,
                    radius,
                    bottom,
                } => {
                    p.fill = c(*fill);
                    p.edge = c(*edge);
                    p.radius = *radius;
                    p.lower = c(*bottom)
                }
                Kind::Text {
                    label,
                    color,
                    size,
                    weight,
                    center,
                } => {
                    p.ty = 1;
                    p.label = label.as_str().into();
                    p.size = *size;
                    p.fill = c(*color);
                    p.weight = *weight;
                    p.center = *center
                }
                Kind::Image(a) => {
                    p.ty = 2;
                    p.full = h;
                    if matches!(a, Art::Preview(_)) {
                        let r = next.layout.details;
                        p.crop = (r.1 + 37 - top).max(0);
                        p.top += p.crop;
                        p.h = (h - p.crop).min(r.1 + r.3 - p.top).max(0);
                    }
                    p.picture = self
                        .images
                        .entry(*a)
                        .or_insert_with(|| {
                            if matches!(a, Art::Preview(_)) {
                                return self.media.frame.clone();
                            }
                            let rgba = art(*a);
                            Image::from_rgba8(SharedPixelBuffer::clone_from_slice(
                                rgba.as_raw(),
                                rgba.width(),
                                rgba.height(),
                            ))
                        })
                        .clone()
                }
            }
            if i < self.model.row_count() {
                self.model.set_row_data(i, p)
            } else {
                updated.push(p)
            }
        }
        self.model.extend(updated);
        while self.model.row_count() > next.nodes.len() {
            self.model.remove(self.model.row_count() - 1);
        }
        self.images
            .retain(|a, _| next.nodes.iter().any(|n| n.kind == Kind::Image(*a)));
        // A separate semantic layer follows the viewport, including modal focus.
        let mut n = 0;
        for (i, &(Rect(left, top, w, h), hit)) in next.hits.iter().enumerate() {
            if matches!(hit, Hit::None | Hit::Scroll(_) | Hit::Cmd("pageScroll"))
                || w <= 0
                || h <= 0
                || w >= next.layout.w
            {
                continue;
            }
            let label = next.title_for(&self.lib, i);
            if label.is_empty() {
                continue;
            }
            let t = Target {
                left,
                top,
                w,
                h,
                label: label.into(),
                index: i as i32,
            };
            if n >= self.targets.row_count() {
                self.targets.push(t)
            } else if self.targets.row_data(n).as_ref() != Some(&t) {
                self.targets.set_row_data(n, t)
            }
            n += 1;
        }
        while self.targets.row_count() > n {
            self.targets.remove(self.targets.row_count() - 1);
        }
        self.scene = next;
        if let Some(find) = self.lib.focus.take() {
            if find && width > 0 {
                ui.invoke_find()
            } else {
                ui.invoke_leave()
            }
        }
        for (a, b) in self.lib.work.drain(..) {
            let session = self.lib.session.clone();
            let dialog = rfd::FileDialog::new().set_parent(&ui.window().window_handle());
            std::thread::spawn(move || {
                let result = engine::execute(
                    &session,
                    a.0.to_owned(),
                    a.1.clone(),
                    || dialog,
                    || {
                        let _ = slint::quit_event_loop();
                    },
                );
                post(move |app| {
                    app.lib.finish(a, b, result);
                    true
                });
            });
        }
    }
    fn redraw(&mut self, ui: &Preview) {
        self.refresh(ui, self.scene.layout.w, self.scene.layout.h)
    }
}

type Host = (std::rc::Weak<RefCell<App>>, slint::Weak<Preview>);
thread_local! {static HOST:RefCell<Option<Host>>=const{RefCell::new(None)}}
fn post(f: impl FnOnce(&mut App) -> bool + Send + 'static) {
    let _ = slint::invoke_from_event_loop(move || {
        HOST.with(|host| {
            if let Some((app, ui)) = host.borrow().as_ref() {
                if let (Some(a), Some(u)) = (app.upgrade(), ui.upgrade()) {
                    let mut a = a.borrow_mut();
                    if f(&mut a) {
                        a.redraw(&u)
                    }
                }
            }
        })
    });
}
#[cfg(windows)]
fn caption(ui: &Preview) {
    use raw_window_handle::{HasWindowHandle, RawWindowHandle};
    use windows_sys::Win32::Graphics::Dwm::*;
    let handle = ui.window().window_handle();
    let Ok(window) = handle.window_handle() else {
        return;
    };
    if let RawWindowHandle::Win32(h) = window.as_raw() {
        use windows_sys::Win32::{Graphics::Gdi::*, UI::WindowsAndMessaging::GetWindowRect};
        // Keep the complete frame in the work area, including on scaled laptop displays.
        unsafe {
            let hwnd = h.hwnd.get() as _;
            let mut monitor: MONITORINFO = std::mem::zeroed();
            monitor.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
            let mut frame = std::mem::zeroed();
            if GetMonitorInfoW(
                MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST),
                &mut monitor,
            ) != 0
                && GetWindowRect(hwnd, &mut frame) != 0
            {
                let r = monitor.rcWork;
                let (width, height) = (r.right - r.left, r.bottom - r.top);
                let (fw, fh) = (frame.right - frame.left, frame.bottom - frame.top);
                let size = ui.window().size();
                if fw > width || fh > height {
                    ui.window().set_size(slint::PhysicalSize::new(
                        size.width
                            .saturating_sub(fw.saturating_sub(width).max(0) as u32),
                        size.height
                            .saturating_sub(fh.saturating_sub(height).max(0) as u32),
                    ));
                }
                ui.window().set_position(slint::PhysicalPosition::new(
                    r.left + (width - fw).max(0) / 2,
                    r.top + (height - fh).max(0) / 2,
                ));
            }
        }
        for (key, value) in [
            (DWMWA_USE_IMMERSIVE_DARK_MODE, 1u32),
            (DWMWA_CAPTION_COLOR, 0x2f1f14),
            (DWMWA_TEXT_COLOR, 0xffffff),
            (DWMWA_BORDER_COLOR, 0x483c32),
        ] {
            // The borrowed window stays alive throughout the synchronous DWM call.
            unsafe {
                DwmSetWindowAttribute(
                    h.hwnd.get() as _,
                    key as _,
                    std::ptr::from_ref(&value).cast(),
                    4,
                );
            }
        }
    }
}
use std::sync::{
    atomic::{AtomicU64, Ordering},
    Arc, Mutex,
};
#[derive(Default)]
struct Media {
    path: Option<(std::path::PathBuf, u64)>,
    generation: Arc<AtomicU64>,
    paused: Arc<std::sync::atomic::AtomicBool>,
    lock: Arc<Mutex<()>>,
    frame: Image,
    serial: u64,
    timer: slint::Timer,
}
impl Media {
    fn request(&mut self, l: &mut State, w: i32) {
        let visible = l.details && !(l.configs && l.configs_front && w < 1300);
        let path = if visible {
            l.board
                .find(&l.primary)
                .ok()
                .filter(|m| m.installed && m.meta.source != "Game")
                .map(|m| (m.meta.path.clone(), l.scan))
        } else {
            None
        };
        if path == self.path {
            return;
        }
        self.path = path.clone();
        self.frame = Image::default();
        l.artwork = None;
        l.offset[3] = 0;
        let counter = self.generation.clone();
        let key = counter.fetch_add(1, Ordering::Relaxed) + 1;
        self.timer.stop();
        let Some((path, _)) = path else { return };
        let paused = self.paused.clone();
        let lock = self.lock.clone();
        self.timer.start(
            slint::TimerMode::SingleShot,
            Duration::from_millis(90),
            move || {
                let path = path.clone();
                let counter = counter.clone();
                let lock = lock.clone();
                let paused = paused.clone();
                std::thread::spawn(move || {
                    let Ok(_guard) = lock.lock() else { return };
                    let stale = || counter.load(Ordering::Relaxed) != key;
                    if stale() {
                        return;
                    }
                    let Ok(Some(preview)) = engine::preview(&path) else {
                        return;
                    };
                    let deliver = |rgba: image::RgbaImage| {
                        if stale() {
                            return;
                        }
                        let (tx, rx) = std::sync::mpsc::channel();
                        post(move |a| {
                            let mut layout = false;
                            if a.media.generation.load(Ordering::Relaxed) == key {
                                let (w, h) = rgba.dimensions();

                                a.media.frame = Image::from_rgba8(
                                    SharedPixelBuffer::clone_from_slice(rgba.as_raw(), w, h),
                                );
                                // GIF updates need only replace one image. Keep text and hit targets intact.
                                if let Some((serial, iw, ih)) = a.lib.artwork {
                                    if (iw, ih) == (w, h) {
                                        let art = Art::Preview(serial);
                                        if let Some(i) = a
                                            .scene
                                            .nodes
                                            .iter()
                                            .position(|n| n.kind == Kind::Image(art))
                                        {
                                            let mut part = a.model.row_data(i).unwrap();
                                            part.picture = a.media.frame.clone();
                                            a.images.insert(art, part.picture.clone());
                                            a.model.set_row_data(i, part);
                                        }
                                    } else {
                                        layout = true
                                    }
                                } else {
                                    layout = true
                                }
                                if layout {
                                    a.media.serial += 1;
                                    a.lib.artwork = Some((a.media.serial, w, h))
                                }
                            }
                            let _ = tx.send(());
                            layout
                        });
                        let _ = rx.recv_timeout(Duration::from_secs(2));
                    };
                    let bytes = match preview {
                        engine::Preview::Still(img) => {
                            deliver(img.into_rgba8());
                            return;
                        }
                        engine::Preview::Animation(bytes) => bytes,
                    };
                    use image::AnimationDecoder;
                    while !stale() {
                        let Ok(gif) =
                            image::codecs::gif::GifDecoder::new(std::io::Cursor::new(&bytes))
                        else {
                            return;
                        };
                        let mut count = 0;
                        for frame in gif.into_frames() {
                            while paused.load(Ordering::Relaxed) && !stale() {
                                std::thread::sleep(Duration::from_millis(120))
                            }
                            let Ok(frame) = frame else { return };
                            if stale() {
                                return;
                            }
                            let (a, b) = frame.delay().numer_denom_ms();
                            let rgba = frame.into_buffer();
                            deliver(if rgba.width() > 560 || rgba.height() > 560 {
                                image::DynamicImage::ImageRgba8(rgba)
                                    .thumbnail(560, 560)
                                    .into_rgba8()
                            } else {
                                rgba
                            });
                            count += 1;
                            let mut delay = (a / b.max(1)).max(25);
                            while delay > 0 && !stale() {
                                std::thread::sleep(Duration::from_millis(delay.min(40) as u64));
                                delay = delay.saturating_sub(40)
                            }
                        }
                        if count < 2 {
                            return;
                        }
                    }
                });
            },
        );
    }
}
impl State {
    fn tick(&mut self, ui: &Preview) -> bool {
        let mut dirty = false;
        if self
            .notice
            .as_ref()
            .is_some_and(|(_, until)| *until <= Instant::now())
        {
            self.notice = None;
            self.current = false;
            dirty = true
        }
        if self.pages.is_empty()
            && !self.tooltip
            && self
                .hover_since
                .is_some_and(|t| t.elapsed().as_millis() > 525)
        {
            self.tooltip = true;
            dirty = true
        }
        if self.closing {
            return dirty;
        }
        if self.ready
            && self.busy.is_empty()
            && self.pages.is_empty()
            && !self.watching
            && self.press == Hit::None
            && (!ui.window().is_minimized() || !arr(&self.fields["removing"]).is_empty())
            && self.last_watch.is_some_and(|t| t.elapsed().as_secs() >= 3)
        {
            self.watching = true;
            self.background("watch");
            dirty = true
        }
        if self.running.is_some() || matches!(self.busy, "install" | "resume") {
            if let Some(p) = self
                .session
                .progress(false, self.progress.as_ref().map(|p| p.revision))
            {
                if !p.message.is_empty() {
                    self.message = if p.total > 0 {
                        format!("{} · {}/{}", p.message, p.done, p.total)
                    } else {
                        p.message.clone()
                    }
                }
                self.progress = Some(p);
                dirty = true
            }
        }
        dirty
    }
    fn activate(&mut self, scene: &Scene, h: Hit) {
        match h {
            Hit::Action(i) => {
                if let Some(a) = scene.actions.get(i) {
                    let trigger = scene
                        .hits
                        .iter()
                        .find(|(_, h)| *h == Hit::Action(i))
                        .map(|x| x.0);
                    let depth = self.pages.len();
                    if self.modal() == "configMenu" || self.modal() == "importMenu" {
                        self.pop()
                    }
                    self.fire(a.clone());
                    if self.pages.len() > depth && matches!(self.modal(), "dropdown" | "configMenu")
                    {
                        self.page_mut().trigger = trigger;
                    }
                }
            }
            Hit::Cmd("configs") => self.fire(Action("configs", json!(scene.layout.configs.2 == 0))),
            Hit::Cmd("saves" | "actions") => {
                let trigger = scene.hits.iter().find(|(_, hit)| *hit == h).map(|v| v.0);
                if let Hit::Cmd(name) = h {
                    self.fire(cmd(name))
                }
                if matches!(self.modal(), "importMenu" | "actions") {
                    self.page_mut().trigger = trigger
                }
            }
            Hit::Cmd(name) => self.fire(cmd(name)),
            Hit::Toggle => self.fire(Action(
                "toggle",
                json!(if scene.layout.details.2 > 0 {
                    "closed"
                } else {
                    "open"
                }),
            )),
            Hit::Item(s, i) => {
                self.select(s, i, false, false, true);
                self.reveal = true
            }

            Hit::Reset => self.fire(mode("reset", &[])),
            Hit::Swap(s, i) => {
                if i < group(&self.board, s).len() {
                    self.select(s, i, false, false, false);
                    self.fire(mode("swap", std::slice::from_ref(&self.primary)))
                }
            }
            Hit::Sort => {
                self.reversed = !self.reversed;
                self.offset[0] = 0;
                self.offset[2] = 0;
                self.reindex()
            }
            Hit::Chip(s, m) => {
                self.filter[s] ^= m;
                self.offset[s] = 0;
                self.reindex()
            }
            Hit::Clear => self.clear(),
            _ => (),
        }
    }
    fn pointer(&mut self, scene: &Scene, k: i32, x: i32, y: i32, c: bool, shift: bool) -> bool {
        let hit = scene.hit(x, y);
        let changed = self.hover != hit || self.tooltip;
        if k == 0 && self.pos != (x, y) && hit != Hit::None {
            self.cursor = None;
        }
        self.pos = (x, y);
        self.hover = hit;
        self.tooltip = false;
        self.hover_since = if hit == Hit::None || k != 0 || !self.pages.is_empty() {
            None
        } else {
            Some(Instant::now())
        };
        if k == 1 {
            self.press = hit;
            if !matches!(hit, Hit::Item(..))
                && !matches!(hit, Hit::Action(i) if scene.actions[i].0 == "reviewValue")
            {
                self.last = None
            }
            self.down = (x, y);
            self.cursor = None
        }
        if k == 3 {
            if self.pages.last().is_some_and(Page::is_menu) {
                self.pop();
                if hit == Hit::Cmd("dismiss") {
                    // A second right click can retarget the menu without a dismissal click.
                    let underlying = Scene::draw(self, scene.layout.w, scene.layout.h);
                    return self.pointer(&underlying, k, x, y, c, shift);
                }
                return true;
            }
            if self.modal() == "configs" {
                if let Hit::Action(i) = hit {
                    if let Some(Action("choose" | "configMenu", name)) = scene.actions.get(i) {
                        if !crate::dialogs::has_preset_menu(self, txt(name)) {
                            self.fire(Action("choose", name.clone()));
                            return true;
                        }
                        self.fire(Action("configMenu", name.clone()));
                        if self.modal() == "configMenu" {
                            self.page_mut().trigger = Some(Rect(x, y, 0, 0))
                        }
                    }
                }
            } else if self.pages.is_empty() {
                if let Hit::Item(s, i) | Hit::Swap(s, i) = hit {
                    if !self.selected.contains(&self.row(s, i).meta.id) {
                        self.select(s, i, false, false, false)
                    } else {
                        self.primary = self.row(s, i).meta.id.clone()
                    }
                    if self.row(s, i).meta.source != "Game" {
                        self.push(Page::new("actions", json!([x, y])))
                    }
                }
            }
            return true;
        }
        if self.press == Hit::Cmd("pageScroll") {
            if let Some((rect, _)) = scene
                .hits
                .iter()
                .find(|(_, hit)| *hit == Hit::Cmd("pageScroll"))
            {
                self.page_mut().scroll =
                    (((y - rect.1) as f32 / rect.3 as f32 * scene.max_page as f32).round() as usize)
                        .min(scene.max_page)
            }
        }
        if let Hit::Scroll(s) = self.press {
            let (start, span) = scene.layout.track(s);
            let max = scene.layout.max[s];
            let len = thumb_size(max, span);
            let offset = self
                .pages
                .last()
                .and_then(|p| p.review.as_ref())
                .map_or(self.offset[s], |review| {
                    review.scroll[s] as i32 * crate::dialogs::review::ROW
                });
            if k == 1 {
                let top = start + (span - len) * offset / max.max(1);
                self.down.1 = if y >= top && y < top + len {
                    y - top
                } else {
                    len / 2
                }
            }
            let next =
                (((y - start - self.down.1) as i64 * max as i64 / (span - len).max(1) as i64)
                    as i32)
                    .clamp(0, max);
            if let Some(review) = self.pages.last_mut().and_then(|p| p.review.as_mut()) {
                let row = crate::dialogs::review::ROW;
                review.scroll[s] = ((next + row / 2) / row) as usize;
            } else {
                self.offset[s] = next;
            }
        }
        if k == 0 {
            if let Hit::Item(s, i) = self.press {
                if !self.dragging
                    && s < 2
                    && i < group(&self.board, s).len()
                    && (self.down.0.abs_diff(x) > 5 || self.down.1.abs_diff(y) > 5)
                {
                    if !self.selected.contains(&self.row(s, i).meta.id) {
                        self.select(s, i, false, false, false)
                    }
                    self.dragging = true
                }
            }
            return changed || self.press != Hit::None;
        }
        if k == 2 {
            let pressed = std::mem::take(&mut self.press);
            if std::mem::take(&mut self.dragging) {
                if let (Hit::Item(from, _), Some(to)) = (pressed, scene.layout.side(x, y)) {
                    if to < 2 && from != to {
                        self.move_selected()
                    }
                }
            } else if hit == pressed {
                if let Hit::Item(s, i) = hit {
                    let double = self.last.as_ref().is_some_and(|(id, t)| {
                        *id == self.row(s, i).meta.id && t.elapsed().as_millis() < 450
                    });
                    self.select(s, i, c, shift, true);
                    if double && !c && !shift && s != 2 {
                        self.move_selected();
                        self.last = None
                    } else {
                        self.last = Some((self.primary.clone(), Instant::now()))
                    }
                } else if matches!(hit, Hit::Action(i) if scene.actions[i].0 == "reviewValue") {
                    let id = format!("review:{hit:?}");
                    let double = self
                        .last
                        .take()
                        .is_some_and(|(key, t)| key == id && t.elapsed().as_millis() < 450);
                    self.activate(scene, hit);
                    if double {
                        self.fire(cmd("reviewToggle"));
                    } else {
                        self.last = Some((id, Instant::now()))
                    }
                } else {
                    self.activate(scene, hit)
                }
            }
        }
        true
    }
    fn wheel(&mut self, scene: &Scene, x: i32, y: i32, d: i32) -> bool {
        self.tooltip = false;
        self.hover_since = None;
        if !self.pages.is_empty() {
            let p = self.page_mut();
            if let Some(review) = &mut p.review {
                if let Some(side) = scene
                    .layout
                    .review_tables
                    .iter()
                    .position(|r| r.contains(x, y))
                {
                    let max = (scene.layout.max[side] / crate::dialogs::review::ROW) as usize;
                    review.scroll[side] = review.scroll[side]
                        .saturating_add_signed((d.signum() * 3) as isize)
                        .min(max);
                }
                self.cursor = None;
                self.last = None;
                return true;
            }
            p.scroll = p
                .scroll
                .saturating_add_signed((d.signum() * 3) as isize)
                .min(scene.max_page);
            self.cursor = None;
            return true;
        }
        if let Some(s) = scene.layout.side(x, y) {
            self.offset[s] = (self.offset[s] + d).clamp(0, scene.layout.max[s]);
            true
        } else {
            false
        }
    }
    fn key(&mut self, key: &str, c: bool, shift: bool, field: bool, scene: &Scene) -> bool {
        if !self.pages.is_empty() {
            if self.pages.last().is_some_and(Page::is_menu) && matches!(key, "Tab" | "Escape") {
                self.pop();
                return true;
            }
            if self.modal() == "configs"
                && key == "F10"
                && shift
                && self.page().flags["backups"] != true
            {
                let selected = txt(&self.page().data);
                if let Some((_,hit))=scene.choices.iter().find(|(_,h)|matches!(h,Hit::Action(i) if scene.actions[*i].0=="configMenu"&&scene.actions[*i].1==selected)){
                    self.activate(scene,*hit)
                }
                return true;
            }
            if key == "Escape" {
                self.fire(cmd("dismiss"));
                return true;
            }
            if self.modal() == "review" && self.cursor.is_none() && self.busy.is_empty() {
                if field && matches!(key, "Enter" | "Down") {
                    self.focus = Some(false);
                    return true;
                }
                if !field
                    && self
                        .page_mut()
                        .review
                        .as_mut()
                        .unwrap()
                        .navigate(key, &scene.layout.review_tables)
                {
                    return true;
                }
            }
            if key == "Enter" && field {
                match self.modal() {
                    "name" => self.fire(cmd("submitName")),
                    "settings" => self.fire(cmd("link")),
                    "custom" => self.fire(cmd("custom")),
                    _ => return false,
                }
                return true;
            }
            if !field
                && scene.layout.input.2 > 0
                && (c && key.eq_ignore_ascii_case("f")
                    || key == "Tab" && self.cursor.is_none() && !shift)
            {
                self.focus = Some(true);
                return true;
            }
            if field && key != "Tab" {
                return false;
            }
            let n = scene.choices.len();
            if matches!(
                key,
                "Tab" | "Down" | "Up" | "Left" | "Right" | "Home" | "End"
            ) && n > 0
            {
                let back = matches!(key, "Up" | "Left") || key == "Tab" && shift;
                self.cursor = Some(match key {
                    "Home" => 0,
                    "End" => n - 1,
                    _ if back => (self.cursor.unwrap_or(0) + n - 1) % n,
                    _ => (self.cursor.unwrap_or(n - 1) + 1) % n,
                });
                self.focus = Some(false);
                return true;
            }
            if matches!(key, "Enter" | " ") {
                if let Some((_, hit)) = self.cursor.and_then(|i| scene.choices.get(i)) {
                    self.activate(scene, *hit)
                }
                return true;
            }
            if matches!(key, "PageDown" | "PageUp") {
                return self.wheel(scene, 0, 0, if key == "PageDown" { 1 } else { -1 });
            }
            return false;
        }
        if !self.ready {
            return false;
        }
        if key == "Escape" {
            self.cursor = None;
            self.clear();
            self.focus = Some(false);
            return true;
        }
        if key == "Tab" && !scene.choices.is_empty() && !field {
            let len = scene.choices.len();
            self.cursor = Some(if shift {
                (self.cursor.unwrap_or(0) + len - 1) % len
            } else {
                (self.cursor.unwrap_or(len - 1) + 1) % len
            });
            return true;
        }
        if let Some((_, h)) = self.cursor.and_then(|i| scene.choices.get(i)) {
            if matches!(key, "Enter" | " ") {
                let h = *h;
                self.cursor = None;
                self.activate(scene, h);
                return true;
            }
            self.cursor = None;
        }
        if c {
            match key.to_lowercase().as_str() {
                "f" => self.focus = Some(true),
                "s" => self.fire(cmd("save")),
                "z" if !field && self.fields["undo"] == true => self.fire(mode("undo", &[])),
                "a" if !field => {
                    if let Some((s, _)) = self.position() {
                        self.selected = self.visible[s]
                            .iter()
                            .map(|&i| self.row(s, i).meta.id.clone())
                            .collect()
                    }
                }
                _ => return false,
            }
            return true;
        }
        if field {
            if matches!(key, "Down" | "Enter" | "Tab") {
                self.focus = Some(false);
                self.reveal = true;
                return true;
            }
            return false;
        }
        if key == "F10" && shift {
            if self
                .board
                .find(&self.primary)
                .is_ok_and(|r| r.meta.source != "Game")
            {
                self.fire(cmd("actions"))
            }
            return true;
        }
        let (s, i) = self.position().unwrap_or((1, 0));
        let len = self.visible[s].len();
        let at = self.visible[s]
            .iter()
            .position(|&j| j == i)
            .unwrap_or_default();
        let page = ((scene.layout.lists[s].3 - 40) / self.row_height()).max(1) as usize;
        let side = s;
        let n = match key {
            "Down" => at + 1,
            "Up" => at.saturating_sub(1),
            "PageDown" => at + page,
            "PageUp" => at.saturating_sub(page),
            "Home" => 0,
            "End" => len.saturating_sub(1),

            "Enter" | " " => {
                if s != 2 && self.visible[s].contains(&i) {
                    self.move_selected()
                }
                return true;
            }
            "Right" if s == 0 => 0,
            "Left" if s == 1 => 0,
            _ => return false,
        };
        if matches!(key, "Right" | "Left") {
            if self.visible[s].contains(&i) {
                self.move_selected()
            }
            return true;
        }
        if let Some(&j) = self.visible[side].get(n.min(self.visible[side].len().saturating_sub(1)))
        {
            self.select(side, j, false, shift && key != "Tab", true);
            self.reveal = true
        }
        true
    }
}

pub fn run() -> Result<(), slint::PlatformError> {
    let backend = "skia";
    let selector = slint::BackendSelector::new()
        .backend_name("winit".into())
        .renderer_name(backend.into());
    #[cfg(windows)]
    let selector = selector.with_winit_window_attributes_hook(|attributes| {
        use winit::platform::windows::{Color, WindowAttributesExtWindows};
        attributes
            .with_title_background_color(Some(Color::from_rgb(20, 31, 47)))
            .with_title_text_color(Color::from_rgb(245, 248, 252))
            .with_border_color(Some(Color::from_rgb(50, 60, 72)))
    });
    selector.select()?;
    // Slint 1.14.1's Skia cache keys typefaces by Fontique blob ID. A weak
    // fallback source can get a fresh ID after each layout, retaining copies.
    // Keep references to our text families alive for this window's lifetime.

    let _sources = {
        let mut db = i_slint_common::sharedfontique::get_collection();
        use i_slint_common::sharedfontique::fontique::Script;
        for script in [*b"Hani", *b"Hang", *b"Hira", *b"Kana", *b"Arab", *b"Cyrl"] {
            let ids = db.fallback_families(Script(script)).collect::<Vec<_>>();
            for id in ids {
                if let Some(face) = db
                    .family(id)
                    .and_then(|family| family.default_font().cloned())
                {
                    face.load(Some(&mut db.source_cache));
                }
            }
        }
        for name in ["Arial", "Arial Black", "Segoe UI", "Segoe UI Symbol"] {
            if let Some(family) = db.family_by_name(name) {
                for face in family.fonts() {
                    if name == "Segoe UI"
                        || Some(face.source().id())
                            == family.default_font().map(|f| f.source().id())
                    {
                        face.load(Some(&mut db.source_cache));
                    }
                }
            }
        }
        db
    };
    let ui = Preview::new()?;
    ui.set_caption("Progression Launcher".into());
    ui.window().set_size(slint::LogicalSize::new(1360., 820.));
    let model = Rc::new(VecModel::default());
    ui.set_parts(model.clone().into());
    let targets = Rc::new(VecModel::default());
    ui.set_targets(targets.clone().into());
    let mut lib = State::default();
    let mut scene = Scene::draw(&mut lib, 1360, 820);
    scene.nodes.clear();
    let app = Rc::new(RefCell::new(App {
        lib,
        media: Media::default(),
        scene,
        model,
        targets,
        images: HashMap::new(),
    }));
    HOST.with(|h| *h.borrow_mut() = Some((Rc::downgrade(&app), ui.as_weak())));
    let session = app.borrow().lib.session.clone();
    app.borrow_mut().lib.fire(cmd("boot"));

    macro_rules! callback {
        ($name:ident,|$app:ident,$ui:ident,$($arg:ident),*|$body:block)=>{
            let weak=ui.as_weak();let app_ref=app.clone();
            ui.$name(move |$($arg),*|{
                let $ui=&weak.unwrap();let $app=&mut *app_ref.borrow_mut();
                $body
            });
        }
    }
    callback!(on_accessible_activate, |a, u, i| {
        if let Some((_, hit)) = a.scene.hits.get(i as usize) {
            a.lib.activate(&a.scene, *hit);
            a.redraw(u)
        }
    });
    // Slint's changed-width/height callbacks run through a timer. Windows
    // suspends those callbacks in the modal move/size loop. Use the physical
    // client event and update both axes together before the next paint.
    let weak = ui.as_weak();
    let events = app.clone();
    ui.window().on_winit_window_event(move |window, event| {
        use winit::event::WindowEvent;
        let Some(ui) = weak.upgrade() else {
            return EventResult::Propagate;
        };
        let Ok(mut app) = events.try_borrow_mut() else {
            return EventResult::Propagate;
        };
        let a = &mut *app;
        let scale = window.scale_factor() as f64;
        match event {
            WindowEvent::Resized(size) if size.width > 0 && size.height > 0 => {
                let size = size.to_logical::<i32>(scale);
                if (size.width, size.height) != (a.scene.layout.w, a.scene.layout.h) {
                    a.lib.tooltip = false;
                    a.lib.hover_since = None;
                    a.refresh(&ui, size.width, size.height);
                    window.with_winit_window(|w| w.request_redraw());
                }
            }
            WindowEvent::CursorMoved { position, .. } => {
                let pt = position.to_logical::<i32>(scale);
                if a.lib.pointer(&a.scene, 0, pt.x, pt.y, false, false) {
                    a.redraw(&ui)
                }
            }
            WindowEvent::CursorLeft { .. } if a.lib.press == Hit::None => {
                if a.lib.pointer(&a.scene, 0, -1, -1, false, false) {
                    a.redraw(&ui)
                }
            }
            WindowEvent::Focused(false) => {
                a.lib.press = Hit::None;
                a.lib.dragging = false;
                a.lib.hover = Hit::None;
                a.lib.pos = (-1, -1);
                a.lib.tooltip = false;
                a.lib.hover_since = None;
                if a.lib.pages.last().is_some_and(Page::is_menu) {
                    a.lib.pop()
                }
                a.redraw(&ui)
            }
            _ => (),
        }
        EventResult::Propagate
    });
    callback!(on_search, |a, u, s| {
        a.lib.search(s.to_string());
        a.redraw(u)
    });
    callback!(on_pointer, |a, u, k, x, y, c, s| {
        if a.lib.pointer(&a.scene, k, x, y, c, s) {
            a.redraw(u)
        }
    });
    callback!(on_wheel, |a, u, x, y, d| {
        if a.lib.wheel(&a.scene, x, y, -d) {
            a.redraw(u)
        }
    });
    callback!(on_handle, |a, u, t, c, s, field| {
        use slint::platform::Key;
        let keys = [
            (Key::DownArrow, "Down"),
            (Key::UpArrow, "Up"),
            (Key::LeftArrow, "Left"),
            (Key::RightArrow, "Right"),
            (Key::Return, "Enter"),
            (Key::Escape, "Escape"),
            (Key::Tab, "Tab"),
            (Key::F10, "F10"),
            (Key::Home, "Home"),
            (Key::End, "End"),
            (Key::PageUp, "PageUp"),
            (Key::PageDown, "PageDown"),
        ];
        let k = keys
            .into_iter()
            .find(|(key, _)| t.starts_with(char::from(*key)))
            .map_or(t.as_str(), |v| v.1);
        if a.lib.key(k, c, s, field, &a.scene) {
            a.redraw(u);
            true
        } else {
            false
        }
    });
    let weak = ui.as_weak();
    let closing = app.clone();
    ui.window().on_close_requested(move || {
        let mut a = closing.borrow_mut();
        if let Some(message) = a.lib.session.request_close() {
            a.lib.closing = true;
            a.lib.message = message.into();
            a.lib.pages.clear();
            a.redraw(&weak.unwrap());
            slint::CloseRequestResponse::KeepWindowShown
        } else {
            slint::CloseRequestResponse::HideWindow
        }
    });
    let timer = slint::Timer::default();
    let weak = ui.as_weak();
    let ticking = app.clone();
    timer.start(
        slint::TimerMode::Repeated,
        Duration::from_millis(120),
        move || {
            if let Some(u) = weak.upgrade() {
                let mut a = ticking.borrow_mut();
                a.media.paused.store(
                    u.window().is_minimized() || !a.lib.pages.is_empty(),
                    Ordering::Relaxed,
                );
                if a.lib.tick(&u) {
                    a.redraw(&u)
                }
            }
        },
    );
    ui.show()?;
    #[cfg(windows)]
    caption(&ui);
    app.borrow_mut().redraw(&ui);
    let result = slint::run_event_loop();
    session.finish_settings();
    result
}
