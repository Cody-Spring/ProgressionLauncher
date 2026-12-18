use crate::state::*;
use serde_json::json;

pub const BG: u32 = 0x141f2f;
const EDGE: u32 = 0x323c48;
const PANEL: u32 = 0x101926;
const ICE: u32 = 0x87d5df;
const FG: u32 = 0xe8edf3;
const DIM: u32 = 0xb7c4d2;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Art {
    Symbol(crate::icons::Icon, u32),
    Play,
    Up,
    Down,
    SortUp,
    SortDown,
    Narrow,
    Medium,
    Normal,
    Wide,
    Large,
    Logo,
    Preview(u64),
    WorkshopDual,
    Absent,
    Missing,
    Brew,
    Disabled,
    Unpacked,
    Repair,
    Waiting,
    Download,
    Extras,
    Check,
    Caution,
    Game,
    Folder,
    Dual,
    Steam,
    Refresh,
    Change,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Hit {
    #[default]
    None,
    Item(usize, usize),
    Swap(usize, usize),
    Action(usize),
    Cmd(&'static str),
    Scroll(usize),
    Toggle,
    Sort,
    Chip(usize, u16),
    Clear,
    Reset,
}
#[derive(Clone, Copy, Debug, PartialEq, Default)]
pub struct Rect(pub i32, pub i32, pub i32, pub i32);
impl Rect {
    pub fn contains(self, x: i32, y: i32) -> bool {
        x >= self.0 && x < self.0 + self.2 && y >= self.1 && y < self.1 + self.3
    }
}
#[derive(Clone, PartialEq)]
pub enum Kind {
    Box {
        fill: u32,
        edge: u32,
        radius: i32,
        bottom: u32,
    },
    Text {
        label: String,
        color: u32,
        size: i32,
        weight: i32,
        center: bool,
    },
    Image(Art),
}
#[derive(Clone, PartialEq)]
pub struct Node {
    pub rect: Rect,
    pub kind: Kind,
}

#[derive(Default)]
pub struct Layout {
    pub w: i32,
    pub h: i32,
    pub pad: i32,
    pub header: i32,
    pub bottom: i32,
    pub lists: [Rect; 3],
    pub input: Rect,
    pub review_tables: [Rect; 2],
    pub review_detail: (Rect, String),
    pub details: Rect,
    pub configs: Rect,
    pub max: [i32; 5],
    pub activity: Rect,
    pub alert: i32,
}
impl Layout {
    pub fn new(w: i32, h: i32, l: &State) -> Self {
        let pad = if w <= 1120 { 10 } else { 18 };
        let header = if w <= 1180 {
            92
        } else {
            ((h * 14 + 50) / 100).clamp(98, 145)
        };
        let alert = if !txt(&l.fields["error"]).is_empty() || !l.upgrade.is_null() {
            35
        } else {
            0
        };
        let top = header + 51 + alert;
        let bottom = h - if w <= 1120 { 42 } else { 49 };
        let ah = if l.activity {
            (h / 7).min(120).min((bottom - top - 330).max(0))
        } else {
            0
        };
        let end = bottom - ah;
        let side = l.opt("configs_side");
        let single = w < 1300 && l.details && l.configs && side;
        let dw = if l.details && (!single || !l.configs_front) {
            (w * 22 / 100).clamp(240, 290)
        } else {
            0
        };
        let cw = if side && l.configs && (!single || l.configs_front) {
            (w * 22 / 100).clamp(248, 302)
        } else {
            0
        };
        let left = l.fields["options"]["side"] == "left";
        let details = Rect(if left { pad } else { w - pad - dw }, top, dw, end - top);
        let configs = Rect(if left { w - pad - cw } else { pad }, top, cw, end - top);
        let x = pad
            + if left {
                dw + 16
            } else if side {
                cw + 16
            } else {
                0
            };
        let usable = w - 2 * pad - dw - cw - 26 - if side { 16 } else { 0 };
        let lw = (usable * 100 + 108) / 216;
        let mh = if l.board.missing.is_empty() {
            0
        } else {
            (l.visible[2].len().max(1) as i32 * l.row_height() + 120).min((end - top) / 2)
        };
        let lists = [
            Rect(x, top + 36 + mh, lw, end - top - 36 - mh),
            Rect(x + lw + 10, top + 36, usable - lw, end - top - 36),
            Rect(x, top + 71, lw, (mh - 80).max(0)),
        ];
        let input = Rect(
            pad + 70,
            header + 11,
            w - 2 * pad
                - 70
                - if l.query.is_empty() && l.filter == [0; 3] {
                    0
                } else {
                    109
                },
            31,
        );
        let mut max = [0; 5];
        for s in 0..3 {
            max[s] = (l.visible[s].len() as i32 * l.row_height() - (lists[s].3 - 40)).max(0)
        }
        max[4] = (arr(&l.packs["names"]).len() as i32 * 34 + 134 - configs.3).max(0);
        Self {
            w,
            h,
            pad,
            header,
            bottom,
            lists,
            input,
            review_tables: Default::default(),
            review_detail: Default::default(),
            details,
            configs,
            max,
            activity: Rect(pad, end, w - pad * 2, ah),
            alert,
        }
    }
    pub fn side(&self, x: i32, y: i32) -> Option<usize> {
        if self.details.contains(x, y) {
            Some(3)
        } else if self.configs.contains(x, y) {
            Some(4)
        } else {
            self.lists.iter().position(|r| r.contains(x, y))
        }
    }
    pub fn track(&self, s: usize) -> (i32, i32) {
        if let Some(r) = self.review_tables.get(s).filter(|r| r.3 > 0) {
            (r.1, r.3)
        } else if s >= 3 {
            let r = if s == 3 { self.details } else { self.configs };
            (r.1 + 45, (r.3 - 113).max(14))
        } else {
            let r = self.lists[s];
            (r.1 + 48, (r.3 - 62).max(14))
        }
    }
    pub fn max_scroll(&self, _: &State, s: usize) -> i32 {
        self.max[s]
    }
}
pub fn wrap(text: &str, width: i32) -> Vec<String> {
    let mut out = vec![];
    for paragraph in text.lines() {
        let mut line = String::new();
        let mut used = 0;
        for word in paragraph.split_whitespace() {
            let size = |c: char| match c {
                'i' | 'l' | '.' | ',' | '!' | '\'' | ' ' => 4,
                'm' | 'w' | 'W' | 'M' => 12,
                _ if c.is_ascii() => 8,
                _ => 14,
            };
            if !line.is_empty() && used + word.chars().map(size).sum::<i32>() + 4 > width {
                out.push(std::mem::take(&mut line));
                used = 0
            }
            if !line.is_empty() {
                line.push(' ');
                used += 4
            }
            for c in word.chars() {
                if used + size(c) > width && !line.is_empty() {
                    out.push(std::mem::take(&mut line));
                    used = 0
                }
                line.push(c);
                used += size(c)
            }
        }
        out.push(line);
    }
    out
}

pub fn thumb_size(max: i32, span: i32) -> i32 {
    (span * span / (span + max).max(1)).max(11).min(span)
}
pub struct Scene {
    pub nodes: Vec<Node>,
    pub layout: Layout,
    pub hits: Vec<(Rect, Hit)>,
    pub actions: Vec<Action>,
    pub choices: Vec<(Rect, Hit)>,
    pub max_page: usize,
}
fn count(n: usize) -> String {
    if n >= 1000 {
        format!("{},{:03}", n / 1000, n % 1000)
    } else {
        n.to_string()
    }
}
impl Scene {
    pub fn hit(&self, x: i32, y: i32) -> Hit {
        self.hits
            .iter()
            .rev()
            .find(|(r, _)| r.contains(x, y))
            .map_or(Hit::None, |(_, h)| *h)
    }
    fn add(&mut self, rect: Rect, kind: Kind) {
        if rect.2 > 0 && rect.3 > 0 {
            self.nodes.push(Node { rect, kind })
        }
    }
    pub fn block(&mut self, r: Rect, fill: u32, edge: u32, radius: i32) {
        self.add(
            r,
            Kind::Box {
                fill,
                edge,
                radius,
                bottom: fill,
            },
        )
    }
    pub fn flat(&mut self, r: Rect, fill: u32) {
        self.block(r, fill, fill, 0)
    }
    pub fn label(
        &mut self,
        r: Rect,
        label: impl ToString,
        size: i32,
        color: u32,
        weight: i32,
        center: bool,
    ) {
        self.add(
            r,
            Kind::Text {
                label: label.to_string(),
                color,
                size,
                weight,
                center,
            },
        )
    }
    pub fn text(&mut self, r: Rect, label: impl ToString, size: i32, color: u32) {
        self.label(r, label, size, color, 400, false)
    }
    pub fn image(&mut self, r: Rect, a: Art) {
        self.add(r, Kind::Image(a))
    }
    pub fn button(&mut self, l: &State, r: Rect, hit: Hit, label: &str, size: i32) {
        let disabled = match hit {
            Hit::Cmd("save") => {
                !l.board.dirty || !txt(&l.fields["error"]).is_empty() || !l.busy.is_empty()
            }
            Hit::Cmd("export") => l.board.active.is_empty() || !l.busy.is_empty(),
            Hit::Cmd("saves" | "refresh" | "settings" | "local" | "configs")
            | Hit::Toggle
            | Hit::Reset => !l.busy.is_empty(),
            Hit::Cmd("subMissing" | "getMissing") => !l.busy.is_empty() && l.running.is_none(),
            _ => false,
        };
        if disabled {
            self.block(r, 0x232d39, 0x46515b, 3);
            self.label(r, label, size, 0x91a0ad, 400, true);
            return;
        }
        let active = match hit {
            Hit::Chip(s, m) => l.filter[s] & m != 0,
            _ => label == "Save",
        };
        let (fill, edge) = if l.press == hit && l.hover == hit {
            (0x263849, ICE)
        } else if l.hover == hit && r.contains(l.pos.0, l.pos.1) {
            (0x414d58, 0xb2b8bc)
        } else if active {
            (0x24505a, 0x578e99)
        } else {
            (0x333c45, 0x818389)
        };
        self.block(r, fill, edge, 3);
        self.hits.push((r, hit));
        if let Some(caption) = label.strip_suffix('▾') {
            self.label(
                Rect(r.0, r.1, r.2 - 12, r.3),
                caption.trim_end(),
                size,
                FG,
                400,
                true,
            );
            self.image(Rect(r.0 + r.2 - 17, r.1 + r.3 / 2 - 2, 8, 6), Art::SortDown);
        } else if !label.is_empty() {
            self.label(r, label, size, FG, 400, true)
        }
    }

    pub fn title_for(&self, l: &State, i: usize) -> String {
        let (r, hit) = self.hits[i];
        match hit {
            Hit::Item(s, j) => {
                let m = l.row(s, j);
                return format!(
                    "{} · {} · {}{}",
                    m.meta.name,
                    ["Inactive", "Active", "Missing"][s],
                    m.meta.source,
                    if l.selected.contains(&m.meta.id) {
                        " · Selected"
                    } else {
                        ""
                    }
                );
            }
            Hit::Swap(s, j) => return format!("Switch source for {}", l.row(s, j).meta.name),
            Hit::Chip(_, mask) => return CHIPS[mask.trailing_zeros() as usize].0.into(),
            Hit::Toggle => return "Toggle mod details".into(),
            Hit::Sort => return "Reverse alphabetical order".into(),
            Hit::Cmd("dismiss") => return "Close".into(),
            Hit::Cmd("refresh") => return "Refresh library".into(),
            Hit::Cmd("actions") => return "Mod actions".into(),
            Hit::Cmd("configs") => return "Manage Configs".into(),
            Hit::Action(i) => {
                let Action(op, data) = &self.actions[i];
                match *op {
                    "reviewFile" | "reviewValue" | "reviewToggle" if data.is_number() => {
                        if let Some(label) = l
                            .page()
                            .review
                            .as_ref()
                            .and_then(|r| r.accessible_label(op, data))
                        {
                            return label;
                        }
                    }
                    "choose" | "configName" => return format!("Preset {}", txt(data)),
                    "configMenu" => return format!("Actions for {}", txt(data)),
                    "option" if data[0] == "workers" => {
                        return format!("Set parallel downloads to {}", data[1])
                    }
                    "home" if data["action"] == "toggle" => {
                        let source = if l.draft.is_null() {
                            &l.fields
                        } else {
                            &l.draft
                        };
                        if let Some(pack) =
                            arr(&source["home"]).iter().find(|p| p["id"] == data["id"])
                        {
                            return format!(
                                "{} {}",
                                if pack["enabled"] == true {
                                    "Disable"
                                } else {
                                    "Enable"
                                },
                                txt(&pack["title"])
                            );
                        }
                    }
                    _ => (),
                }
            }
            _ => (),
        }
        self.nodes
            .iter()
            .rev()
            .find_map(|n| {
                if r.contains(n.rect.0 + n.rect.2 / 2, n.rect.1 + n.rect.3 / 2) {
                    if let Kind::Text { label, .. } = &n.kind {
                        return Some(label.clone());
                    }
                }
                None
            })
            .unwrap_or_default()
    }
    pub fn action(&mut self, a: Action) -> Hit {
        self.actions.push(a);
        Hit::Action(self.actions.len() - 1)
    }
    pub fn draw(l: &mut State, w: i32, h: i32) -> Self {
        let g = Layout::new(w.max(920), h.max(540), l);
        if l.reveal {
            if let Some((s, i)) = l.position() {
                if let Some(n) = l.visible[s].iter().position(|&j| i == j) {
                    let y = n as i32 * l.row_height();
                    l.offset[s] = l.offset[s]
                        .min(y)
                        .max(y + l.row_height() - g.lists[s].3 + 40);
                }
            }
            l.reveal = false;
        }
        for s in [0, 1, 2, 4] {
            l.offset[s] = l.offset[s].clamp(0, g.max[s])
        }
        let mut p = Self {
            layout: g,
            nodes: Vec::with_capacity(256),
            hits: Vec::with_capacity(92),
            actions: vec![],
            choices: vec![],
            max_page: 0,
        };
        p.header(l);
        if l.ready {
            if p.layout.alert > 0 {
                let r = Rect(p.layout.pad, p.layout.header + 47, w - p.layout.pad * 2, 30);
                if !txt(&l.fields["error"]).is_empty() {
                    p.button(
                        l,
                        r,
                        Hit::Cmd("paths"),
                        &format!("Review file locations   ·   {}", txt(&l.fields["error"])),
                        14,
                    )
                } else {
                    p.button(
                        l,
                        Rect(r.0, r.1, r.2 - 36, 30),
                        Hit::Cmd("upgrade"),
                        &format!(
                            "Progression Launcher {} is available   ·   Review update",
                            txt(&l.upgrade["tag"])
                        ),
                        14,
                    );
                    p.button(
                        l,
                        Rect(r.0 + r.2 - 30, r.1, 30, 30),
                        Hit::Cmd("hideUpgrade"),
                        "×",
                        18,
                    )
                }
            }
            if !l.board.missing.is_empty() {
                p.list(l, 2)
            }
            p.list(l, 0);
            p.list(l, 1);
            p.inspector(l);
            p.footer(l);
        } else {
            p.hits.clear();
            p.layout.input = Rect(-100, -100, 0, 0);
            p.label(
                Rect(0, h / 2 - 32, w, 42),
                if matches!(l.busy, "initialize" | "migrate") {
                    "Getting Progression from Steam…"
                } else {
                    "Loading your mod lists…"
                },
                22,
                FG,
                700,
                true,
            );
            p.label(
                Rect(0, h / 2 + 14, w, 32),
                "Your installed mods won’t change.",
                15,
                DIM,
                400,
                true,
            );
        }
        if l.dragging {
            let r = Rect(
                (l.pos.0 + 12).min(w - 222),
                (l.pos.1 + 12).min(h - 34),
                218,
                30,
            );
            p.block(r, 0x2b3f57, ICE, 3);
            p.label(
                r,
                if l.selected.len() > 1 {
                    format!("{} mods", l.selected.len())
                } else {
                    l.board
                        .find(&l.primary)
                        .map(|r| r.meta.name.clone())
                        .unwrap_or_default()
                },
                14,
                FG,
                400,
                true,
            );
        }
        if !l.pages.is_empty() {
            if l.ready {
                let r = p.layout.input;
                p.block(r, 0x282b32, 0x545961, 3);
                p.text(Rect(r.0 + 8, r.1, r.2 - 16, 31), &l.query, 14, FG)
            }
            p.dialog(l)
        } else {
            let pos = l.position();
            for &(r, hit) in &p.hits {
                if matches!(hit, Hit::None | Hit::Scroll(..)) {
                    continue;
                }
                if let Hit::Item(s, i) = hit {
                    let selected = pos
                        .filter(|&(side, j)| side == s && l.visible[s].contains(&j))
                        .map(|(_, j)| j)
                        .or_else(|| l.visible[s].first().copied());
                    if selected != Some(i) {
                        continue;
                    }
                }
                if matches!(hit, Hit::Swap(..)) && r.2 < 36 {
                    continue;
                }
                p.choices.push((r, hit));
            }
            if let Some((r, _)) = l.cursor.and_then(|i| p.choices.get(i)) {
                p.flat(Rect(r.0, r.1 + r.3 - 2, r.2, 2), ICE)
            }
            if l.tooltip {
                p.tip(l)
            }
        }
        p
    }

    fn header(&mut self, l: &State) {
        let Layout {
            w,
            pad,
            header: h,
            input,
            ..
        } = self.layout;
        self.image(
            Rect(0, 0, w, h),
            match w {
                ..=1040 => Art::Narrow,
                1041..=1180 => Art::Medium,
                1181..=1480 => Art::Normal,
                1481..=1760 => Art::Wide,
                _ => Art::Large,
            },
        );

        let lw = (w * if w <= 1090 {
            29
        } else if w <= 1180 {
            32
        } else {
            36
        } / 100)
            .clamp(255, 590);
        let lh = (lw * 186 + 516) / 1032;
        self.image(
            Rect(
                if w <= 1180 { 10 } else { 18 } - lw * 20 / 1032,
                (h - lh) / 2,
                lw * 1072 / 1032,
                lh,
            ),
            Art::Logo,
        );
        let small = w <= 1090;
        let narrow = w <= 1180;
        let right = w - if narrow { 10 } else { 18 };
        let y = (h - 69) / 2;
        let pw = if narrow { 150 } else { 186 };
        let x = right - pw;
        let r = Rect(x, y, pw, 42);
        self.hits.push((r, Hit::Cmd("play")));
        let (fill, bottom, edge) = if matches!(l.status.1, Art::Extras | Art::Change) {
            (0xace3ff, 0x78b4da, 0xabdaef)
        } else if r.contains(l.pos.0, l.pos.1) {
            (0xb1ed7a, 0x72c555, 0xd6ffab)
        } else {
            (0x94d163, 0x62a943, 0xa4dc75)
        };
        self.add(
            r,
            Kind::Box {
                fill,
                bottom,
                edge,
                radius: 3,
            },
        );
        self.flat(Rect(x + 2, y + 1, pw - 4, 1), 0xd3f6a1);
        self.image(Rect(x + pw / 2 - 63, y + 13, 14, 16), Art::Play);
        self.label(
            Rect(x + 24, y, pw - 24, 42),
            "PLAY NOW",
            17,
            0x211b12,
            900,
            true,
        );
        let mut x = x - if narrow { 8 } else { 14 } - 34;
        self.button(l, Rect(x, y + 4, 34, 33), Hit::Cmd("refresh"), "", 14);
        self.image(Rect(x + 7, y + 11, 20, 20), Art::Refresh);
        for (title, normal, mid, tiny) in [
            ("Settings", 78, 66, 63),
            ("Look for Progression updates", 206, 206, 188),
            ("Local mod updates", 146, 134, 125),
        ] {
            let width = if small {
                tiny
            } else if narrow {
                mid
            } else {
                normal
            };
            x -= width + 6;
            self.button(
                l,
                Rect(x, y + 4, width, 33),
                Hit::Cmd(match title {
                    "Settings" => "settings",
                    "Local mod updates" => "local",
                    _ => "check",
                }),
                if title.starts_with("Look") {
                    if l.checking {
                        "Checking Steam…"
                    } else if !l.fields["pending"].is_null() {
                        "Progression updates found"
                    } else if l.current {
                        "Progression is up to date"
                    } else {
                        title
                    }
                } else {
                    title
                },
                if small { 13 } else { 14 },
            )
        }
        let (status, art, color) = &l.status;
        let status = l.message().unwrap_or(status);
        let width = if status == "Progression pack fully installed!" {
            216
        } else {
            (status.chars().count() as i32 * 8 + 12).min(w / 2)
        };
        self.image(Rect(right - width - 26, y + 48, 20, 20), *art);
        self.label(
            Rect(right - width, y + 47, width + 2, 22),
            status,
            14,
            if l.message().is_some() { ICE } else { *color },
            700,
            true,
        );
        self.hits.push((
            Rect(right - width - 30, y + 45, width + 30, 26),
            Hit::Cmd("status"),
        ));
        self.text(Rect(pad, input.1, 69, 31), "Find mods", 13, DIM);
        if input.0 + input.2 < w - pad {
            self.button(
                l,
                Rect(w - pad - 102, input.1, 102, 31),
                Hit::Clear,
                "Clear filters",
                14,
            )
        }
    }
    fn bar(&mut self, l: &State, s: usize, x: i32) {
        let (start, span) = self.layout.track(s);
        let max = self.layout.max_scroll(l, s);
        if max == 0 {
            return;
        }
        let len = thumb_size(max, span);
        let y = start + ((span - len) as i64 * l.offset[s] as i64 / max as i64) as i32;
        let gold = if l.hover == Hit::Scroll(s) {
            0xf2b35d
        } else {
            0x9f7a38
        };
        self.image(Rect(x, start - 9, 6, 5), Art::Up);
        self.image(Rect(x, start + span + 4, 6, 5), Art::Down);
        self.block(Rect(x, y, 6, len), gold, gold, 3);
        self.hits
            .push((Rect(x - 3, start - 10, 12, span + 20), Hit::Scroll(s)));
    }
    fn list(&mut self, l: &State, s: usize) {
        let r = self.layout.lists[s];
        let Rect(x, y, w, h) = r;
        let active = s == 1;
        let ids = &l.visible[s];

        let total = group(&l.board, s).len();
        let compact = self.layout.w <= 1120;
        let title = ["Inactive Mods", "Active Mods", "Missing Mods"][s];
        let title = if total == ids.len() {
            format!("{title} · {}", count(total))
        } else {
            format!("{title} · {} / {}", count(ids.len()), count(total))
        };
        let hy = y - if s == 2 { 70 } else { 35 };
        if s == 2 && !ids.is_empty() {
            self.button(
                l,
                Rect(x, hy + 33, w / 2 - 3, 30),
                Hit::Cmd("subMissing"),
                if w < 370 {
                    "Subscribe"
                } else {
                    "Subscribe on Steam"
                },
                14,
            );
            self.button(
                l,
                Rect(x + w / 2 + 3, hy + 33, w / 2 - 3, 30),
                Hit::Cmd("getMissing"),
                if w < 370 {
                    "Local copy"
                } else {
                    "Download Local Copy"
                },
                14,
            )
        }
        let mut right = x + w;
        let reset = active && l.board.edited;
        let chips: Vec<usize> = (0..CHIPS.len())
            .filter(|&k| {
                l.filter[s] & (1 << k) != 0
                    || l.counts[s][k] > 0 && (k != 8 || l.opt("show_game_filter"))
            })
            .collect();
        if chips.len() > 1 || l.filter[s] != 0 || chips.contains(&0) {
            let remaining = w - if reset { 65 } else { 0 } - 130;
            if remaining < chips.len() as i32 * 52 {
                right -= 72;
                let hit = self.action(Action("filters", json!(s)));
                self.button(l, Rect(right, hy, 72, 27), hit, "Filters…", 13);
            } else {
                let full = remaining >= chips.len() as i32 * 176;
                for &k in chips.iter().rev() {
                    let (name, art) = CHIPS[k];
                    let n = count(l.counts[s][k]);
                    let cw = if full {
                        match (k, s) {
                            (9, 1) => 141,
                            (9, _) => 124,
                            (1, _) => 157,
                            (3, _) => 164,
                            _ => 172,
                        }
                    } else {
                        (remaining / chips.len() as i32 - 4).clamp(48, 69)
                    };
                    right -= cw;
                    self.button(l, Rect(right, hy, cw, 27), Hit::Chip(s, 1 << k), "", 13);
                    self.image(Rect(right + 5, hy + 4, 20, 20), art);
                    self.label(
                        Rect(right + 26, hy, cw - 28, 27),
                        if full { format!("{name}  {n}") } else { n },
                        if full { 13 } else { 12 },
                        FG,
                        400,
                        true,
                    );
                    right -= 4;
                }
            }
        }
        if reset {
            let rw = if right - x > 335 { 164 } else { 57 };
            right -= rw;
            self.button(
                l,
                Rect(right, hy, rw, 27),
                Hit::Reset,
                if rw > 60 {
                    "Reset to Progression"
                } else {
                    "Reset"
                },
                13,
            )
        }
        self.text(
            Rect(x, hy - 1, right - x - 2, 29),
            title,
            if right - x < 154 { 14 } else { 17 },
            FG,
        );
        let over = l.dragging
            && r.contains(l.pos.0, l.pos.1)
            && s != 2
            && l.position().is_some_and(|(j, _)| s != j);

        self.block(r, PANEL, if over { ICE } else { EDGE }, 0);
        let left = x + 4;
        let rowx = left + if compact { 9 } else { 13 };
        let lead = if active {
            if compact {
                34
            } else {
                42
            }
        } else {
            0
        };
        let rw = w
            - 8
            - if self.layout.max_scroll(l, s) > 0 {
                10
            } else {
                0
            };

        let rh = l.row_height();
        let top = y + 36;
        let last = ((l.offset[s] + h - 40 + rh - 1) / rh).min(ids.len() as i32);
        for i in l.offset[s] / rh..last {
            let j = ids[i as usize];
            let m = l.row(s, j);
            let id = &m.meta.id;
            let ry = top + i * rh - l.offset[s];
            let row = Rect(
                left,
                ry.max(top),
                rw,
                ((ry + rh).min(y + h - 4) - ry.max(top)).max(0),
            );
            let selected = l.selected.contains(id);
            // Match the reference's translucent hover on both striped
            // backgrounds, including the selected row and its source icon.
            let over = l.pages.is_empty() && row.contains(l.pos.0, l.pos.1);
            let shade = match (selected, i % 2 == 1, over) {
                (true, _, true) => 0x35485f,
                (true, _, false) => 0x2b3f57,
                (false, true, true) => 0x1d2734,
                (false, true, false) => 0x131d2b,
                (false, false, true) => 0x1a2330,
                _ => PANEL,
            };
            self.block(row, shade, if selected { 0x6d8aa6 } else { shade }, 0);
            self.hits.push((row, Hit::Item(s, j)));
            if ry + rh / 2 < top - 1 || ry + rh / 2 > y + h - 4 {
                continue;
            }
            if active {
                self.text(Rect(rowx, ry, lead, rh), j + 1, 12, 0xdde2e6)
            }
            let iconx = rowx + lead;
            let iy = ry + (rh - 20) / 2;
            self.image(
                Rect(iconx, iy, 20, 20),
                CHIPS[symbol(m, l.queued.contains(id))].1,
            );
            if m.meta.source != "Game" && (m.installed || crate::platform::valid_id(id)) {
                let icon = if !m.installed {
                    Art::Absent
                } else {
                    match (m.meta.source == "Local", m.alternate) {
                        (true, true) => Art::Dual,
                        (true, false) => Art::Folder,
                        (false, true) => Art::WorkshopDual,
                        (false, false) => Art::Steam,
                    }
                };
                let rect = Rect(iconx + 24, iy, if m.alternate { 28 } else { 20 }, 20);
                self.image(rect, icon);
                if m.alternate {
                    self.hits.push((rect, Hit::Swap(s, j)))
                }
            }
            let tag = if let Some(percent) = l.progress.as_ref().and_then(|p| p.percent.get(id)) {
                format!("{percent}%")
            } else if let Some((action, _)) = l.running.as_ref().filter(|(_, ids)| ids.contains(id))
            {
                match *action {
                    "download" => "Getting",
                    "subscribe" => "Adding",
                    "unsubscribe" => "Removing",
                    "repair" => "Repairing",
                    _ => "Importing",
                }
                .into()
            } else if l.queued.contains(id) {
                "Queued".into()
            } else if l.masks[s][j] & 1 != 0 {
                "Issue".into()
            } else {
                match m.mode.as_str() {
                    "pinned" => "Pinned",
                    "disabled" => "Disabled",
                    _ => "",
                }
                .into()
            };
            let tw = if tag.is_empty() {
                0
            } else {
                64.min((left + rw - iconx - 110).max(0))
            };
            self.text(
                Rect(iconx + 56, ry, left + rw - iconx - 60 - tw, rh),
                &m.meta.name,
                14,
                FG,
            );
            if tw > 0 {
                self.text(Rect(left + rw - tw, ry, tw, rh), tag, 12, ICE)
            }
        }

        // Cover clipped top and bottom rows just like the list viewport.
        self.flat(Rect(left, y + 4, w - 8, 32), 0x1b2635);
        self.flat(Rect(left, y + 35, w - 8, 1), 0x2b3948);
        self.hits.push((
            Rect(left, y + 4, w - 8, 32),
            if s != 0 { Hit::None } else { Hit::Sort },
        ));
        if active {
            self.text(Rect(rowx, y + 4, lead, 32), "#", 14, 0xdde2e6)
        }
        self.text(
            Rect(rowx + lead, y + 4, w - 80, 32),
            "Mod name",
            14,
            0xdde2e6,
        );
        if s == 0 {
            self.image(
                Rect(rowx + 73, y + 17, 6, 5),
                if l.reversed {
                    Art::SortDown
                } else {
                    Art::SortUp
                },
            )
        }
        if ids.is_empty() {
            self.label(
                Rect(left, y + 70, w - 8, 32),
                "No matching mods",
                14,
                DIM,
                400,
                true,
            )
        }
        self.flat(Rect(left, y + h - 4, w - 8, 3), PANEL);
        self.flat(Rect(left, y + h - 1, w - 8, 1), EDGE);
        self.bar(l, s, x + w - 12);
    }

    fn inspector(&mut self, l: &mut State) {
        let left = l.fields["options"]["side"] == "left";
        for (r, side, hit) in [
            (self.layout.details, left, Hit::Toggle),
            (self.layout.configs, !left, Hit::Cmd("configs")),
        ] {
            if hit != Hit::Toggle && !l.opt("configs_side") {
                continue;
            }
            let x = if side { r.0 + r.2 + 2 } else { r.0 - 14 };
            self.button(
                l,
                Rect(x, r.1 + r.3 / 2 - 24, 12, 48),
                hit,
                if side == (r.2 > 0) { "‹" } else { "›" },
                20,
            )
        }
        let Rect(x, y, w, h) = self.layout.configs;
        if w > 0 {
            self.block(self.layout.configs, PANEL, EDGE, 2);
            self.text(Rect(x + 12, y, w - 22, 36), "CONFIG PRESETS", 13, DIM);
            for (i, name) in arr(&l.packs["names"]).iter().enumerate() {
                let ty = y + 38 + i as i32 * 34 - l.offset[4];
                if ty < y + 30 || ty + 30 > y + h - 82 {
                    continue;
                }
                let hit = self.action(Action("configName", name.clone()));
                let active = name == &l.packs["active"];
                let r = Rect(x + 8, ty, w - 24, 31);
                let hot = l.hover == hit && r.contains(l.pos.0, l.pos.1);
                self.block(
                    r,
                    match (active, hot) {
                        (true, true) => 0x2f4c60,
                        (true, false) => 0x24394c,
                        (_, true) => 0x202e40,
                        _ => PANEL,
                    },
                    if active { 0x466374 } else { PANEL },
                    3,
                );
                let icon = if active {
                    crate::icons::Icon::Check
                } else if name == STOCK {
                    crate::icons::Icon::Box
                } else {
                    crate::icons::Icon::Files
                };
                self.image(
                    Rect(x + 15, ty + 7, 17, 17),
                    Art::Symbol(icon, if active { ICE } else { DIM }),
                );
                self.label(
                    Rect(x + 40, ty, w - 65, 31),
                    txt(name),
                    14,
                    if active { ICE } else { FG },
                    if active { 600 } else { 400 },
                    false,
                );
                self.hits.push((r, hit));
            }
            self.button(
                l,
                Rect(x + 8, y + h - 78, w - 16, 31),
                Hit::Cmd("newConfig"),
                crate::dialogs::SAVE_PRESET,
                14,
            );
            self.button(
                l,
                Rect(x + 8, y + h - 41, w - 16, 31),
                Hit::Cmd("manage"),
                "Manage Configs",
                14,
            );
            self.bar(l, 4, x + w - 10)
        }
        let Rect(x, y, w, h) = self.layout.details;
        if w == 0 {
            return;
        }
        self.block(self.layout.details, PANEL, EDGE, 2);
        let Some((s, i)) = l.position() else {
            self.text(
                Rect(x + 12, y + 42, w - 20, 30),
                "Select a mod to view details",
                14,
                DIM,
            );
            return;
        };
        let m = &group(&l.board, s)[i];
        let a = s == 1;
        let small = self.layout.w <= 1120;
        let left = x + if small { 13 } else { 19 };
        let tw = w - if small { 34 } else { 46 };
        let ph = l.artwork.map_or(0, |(_, iw, ih)| {
            ((w - 12) as i64 * ih as i64 / iw.max(1) as i64).min(310) as i32
        });
        let mut lines = vec![];
        let mut add = |text: &str, size: i32, color: u32, weight: i32, height: i32| {
            for line in wrap(text, tw * 14 / size) {
                lines.push((line, size, color, weight, height))
            }
        };
        let state = if !m.installed {
            "Missing"
        } else if a {
            "Active"
        } else {
            "Inactive"
        };
        add(
            &format!("●  {state}   |   {}", m.collection),
            13,
            if a { 0x98d7b1 } else { DIM },
            700,
            23,
        );
        add(
            &m.meta.name,
            if m.meta.name.len() > 16 { 17 } else { 23 },
            FG,
            700,
            32,
        );
        if !m.meta.author.is_empty() {
            add(&format!("by {}", m.meta.author), 13, DIM, 400, 22)
        }
        let dependency = |id: &str| {
            let name = l
                .board
                .iter()
                .find(|r| r.meta.package == id)
                .map(|r| r.meta.name.as_str())
                .or_else(|| m.meta.dependency_names.get(id).map(String::as_str));
            name.map_or_else(|| id.to_owned(), |n| format!("{n} ({id})"))
        };
        for issue in &m.issue {
            add(
                &issue.strip_prefix("Requires ").map_or_else(
                    || issue.clone(),
                    |id| format!("Requires {}", dependency(id)),
                ),
                14,
                0xffbd72,
                400,
                21,
            )
        }
        static TAGS: std::sync::LazyLock<regex::Regex> =
            std::sync::LazyLock::new(|| regex::Regex::new("<[^>]*>").unwrap());
        add(" ", 12, FG, 400, 14);
        add(
            &TAGS
                .replace_all(&m.meta.description, "")
                .replace("\\n", "\n"),
            if small { 13 } else { 14 },
            FG,
            400,
            if small { 20 } else { 22 },
        );
        for (key, value) in [
            ("Package ID", m.meta.package.as_str()),
            (
                "Mod ID",
                if m.meta.source == "Game" {
                    ""
                } else {
                    &m.meta.id
                },
            ),
            (
                "Source",
                if m.installed {
                    m.meta.source
                } else {
                    "Not installed"
                },
            ),
            ("Override", &m.mode),
        ] {
            if !value.is_empty() {
                add(key, 13, DIM, 700, 26);
                add(value, 14, FG, 400, 20)
            }
        }
        if a {
            add(&format!("Load order   #{}", i + 1), 14, FG, 400, 27)
        }
        if !m.meta.dependencies.is_empty() {
            add("Dependencies", 14, ICE, 700, 32);
            for id in &m.meta.dependencies {
                add(&dependency(id), 14, FG, 400, 21)
            }
        }
        let buttons = if m.meta.source == "Game" {
            0
        } else if m.alternate {
            90
        } else {
            51
        };
        let end = y + h - buttons;
        let max = (49 + ph + lines.iter().map(|t| t.4).sum::<i32>() + 16 + buttons - h).max(0);
        self.layout.max[3] = max;
        l.offset[3] = l.offset[3].clamp(0, max);
        let mut top = y + 37 - l.offset[3];
        if let Some((key, _, _)) = l.artwork {
            if top + ph > y + 37 {
                let pw = l
                    .artwork
                    .map(|(_, iw, ih)| {
                        ((ph as i64 * iw as i64 / ih.max(1) as i64) as i32).min(w - 12)
                    })
                    .unwrap_or(w - 12);
                self.image(Rect(x + (w - pw) / 2, top, pw, ph), Art::Preview(key))
            }
        }
        top += ph + 10;
        for (text, size, color, weight, height) in lines {
            if top >= end {
                break;
            }
            if top + height > y + 37 {
                self.label(
                    Rect(left, top, tw, height),
                    text,
                    size,
                    color,
                    weight,
                    false,
                )
            }
            top += height
        }
        self.flat(Rect(x + 1, y + 1, w - 2, 36), PANEL);
        self.text(Rect(x + 13, y + 1, tw, 36), "MOD DETAILS", 13, DIM);
        self.bar(l, 3, x + w - 9);
        if buttons > 0 {
            self.flat(Rect(x + 1, end, w - 2, buttons - 1), 0x192635);
            self.flat(Rect(x + 1, end, w - 2, 1), EDGE);
            if m.alternate {
                self.button(
                    l,
                    Rect(x + 8, end + 6, w - 16, 34),
                    Hit::Swap(s, i),
                    if m.meta.source == "Local" {
                        "Use Workshop copy"
                    } else {
                        "Use Local copy"
                    },
                    14,
                )
            }
            let workshop = crate::platform::valid_id(&m.meta.id);
            let (label, action) = if workshop {
                (
                    "View on Workshop",
                    Action("open", json!({"action":"workshop","id":m.meta.id})),
                )
            } else if m.installed {
                (
                    "Open mod folder",
                    Action("open", json!({"action":"folder","id":m.meta.id})),
                )
            } else {
                ("Mod actions", cmd("actions"))
            };
            let hit = self.action(action);
            let primary = Rect(x + 8, y + h - 43, w - 65, 35);
            self.block(
                primary,
                if l.hover == hit { 0x2e636c } else { 0x24505a },
                0x67acb7,
                3,
            );
            self.hits.push((primary, hit));
            self.label(primary, label, 14, FG, 600, true);
            self.button(
                l,
                Rect(x + w - 50, y + h - 43, 42, 35),
                Hit::Cmd("actions"),
                "•••",
                13,
            )
        }
    }
    fn tip(&mut self, l: &State) {
        let text=match l.hover{
 Hit::Item(s,i) if i<group(&l.board,s).len()=>{let r=l.row(s,i);format!("{}   ·   {}   ·   {}\n{}",r.meta.name,r.meta.source,CHIPS[symbol(r,false)].0,r.issue.join("\n"))},
 Hit::Chip(_,mask)=>CHIPS[mask.trailing_zeros() as usize].0.into(),
 Hit::Reset=>"Reset to Progression and enabled Homebrew packs. Pins, disabled mods and source choices stay. Ctrl+Z undoes the reset.".into(),
 Hit::Swap(..)=>"Switch between Steam and local copies".into(),Hit::Toggle=>"Toggle mod details".into(),
 Hit::Cmd("refresh")=>"Refresh library".into(),Hit::Cmd("save")=>"Save ModsConfig.xml without launching   ·   Ctrl+S".into(),
 Hit::Cmd("play"|"status")=>l.status.0.clone(),_=>return};
        let lines = wrap(&text, 360);
        let h = lines.len().min(6) as i32 * 20 + 12;
        let x = l.pos.0.min(self.layout.w - 392);
        let y = (l.pos.1 + 19).min(self.layout.h - h - 5);
        self.block(Rect(x, y, 384, h), 0x202d40, 0x698497, 4);
        for (i, line) in lines.iter().take(6).enumerate() {
            self.text(Rect(x + 10, y + 6 + i as i32 * 20, 364, 20), line, 13, FG)
        }
    }

    fn footer(&mut self, l: &State) {
        let Layout {
            pad, w, h, bottom, ..
        } = self.layout;
        let y = bottom + (h - bottom - 30 + 1) / 2;
        let r = w - pad;
        self.flat(Rect(0, bottom, w, h - bottom), BG);
        self.hits.push((Rect(0, bottom, w, h - bottom), Hit::None));

        let Rect(ax, ay, aw, ah) = self.layout.activity;
        if ah > 0 {
            self.flat(Rect(ax, ay, aw, ah), PANEL);
            for (i, msg) in l.logs.iter().take((ah / 20) as usize).enumerate() {
                self.text(Rect(ax + 6, ay + i as i32 * 20, aw - 12, 20), msg, 13, DIM)
            }
            self.hits.push((self.layout.activity, Hit::Cmd("activity")))
        }
        if l.fuzzy && l.queue.is_empty() && l.running.is_none() {
            self.text(Rect(r - 443, y, 174, 30), "Approximate matches", 13, DIM)
        }
        if !l.queue.is_empty() || l.running.is_some() {
            self.button(
                l,
                Rect(r - 385, y, 116, 30),
                Hit::Cmd("jobs"),
                &format!("{} queued", l.queue.len()),
                14,
            )
        }

        if !l.opt("configs_side") {
            self.button(
                l,
                Rect(pad, y, 130, 30),
                Hit::Cmd("configs"),
                "Manage Configs",
                14,
            );
        }
        if w > 1060 {
            self.image(Rect(pad + 146, y + 5, 20, 20), Art::Steam);
            self.text(Rect(pad + 172, y, 110, 30), "Steam Workshop", 13, 0xa3b3c4);
            self.image(Rect(pad + 284, y + 5, 20, 20), Art::Folder);
            self.text(Rect(pad + 312, y, 86, 30), "Local folder", 13, 0xa3b3c4)
        }
        for (dx, width, label) in [
            (60, 60, "Save"),
            (155, 89, "Export list"),
            (262, 101, "Import list…"),
        ] {
            self.button(
                l,
                Rect(r - dx, y, width, 30),
                Hit::Cmd(match label {
                    "Save" => "save",
                    "Export list" => "export",
                    _ => "saves",
                }),
                label,
                14,
            )
        }
    }
}
