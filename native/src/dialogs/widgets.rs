use super::*;
use crate::icons::Icon;
impl Scene {
    pub(super) fn symbol(&mut self, x: i32, y: i32, size: i32, s: Icon, color: u32) {
        self.image(Rect(x, y, size, size), Art::Symbol(s, color));
    }
    pub(super) fn control(&mut self, r: Rect, a: Action) -> Hit {
        let hit = self.action(a);
        self.hits.push((r, hit));
        self.choices.push((r, hit));
        hit
    }
    pub(super) fn tool(&mut self, l: &State, r: Rect, title: &str, icon: Icon, a: Action) {
        let primary = matches!(
            a.0,
            "newConfig" | "link" | "install" | "submitName" | "applyReview"
        ) || a.1["action"] == "detect"
            || a.1["op"] == "switch";
        let danger = a.1["action"] == "remove" || a.1["op"] == "delete";
        let hit = self.control(r, a);
        let over = l.hover == hit;
        let (fill, edge, fg) = if danger {
            (if over { 0x543538 } else { 0x30262e }, 0x805154, 0xffb7ad)
        } else if primary {
            (if over { 0x306773 } else { 0x24505a }, 0x5b9da8, 0xf5fcfe)
        } else {
            (
                if over { 0x3b4b5b } else { 0x2b3745 },
                if over { 0x9cafc1 } else { 0x5e6b79 },
                FG,
            )
        };
        self.block(r, if l.press == hit { 0x1b2834 } else { fill }, edge, 3);
        let pad = if title.is_empty() {
            (r.2 - 16) / 2
        } else {
            ((r.2 - 24 - title.chars().count() as i32 * 7) / 2).clamp(7, 16)
        };
        self.symbol(r.0 + pad, r.1 + (r.3 - 16) / 2, 16, icon, fg);
        if !title.is_empty() {
            self.label(
                Rect(r.0 + pad + 22, r.1, r.2 - pad - 25, r.3),
                title,
                14,
                fg,
                500,
                false,
            )
        }
    }
    pub(super) fn frame(&mut self, l: &State, r: Rect, title: &str, icon: Icon) {
        let Rect(x, y, w, h) = r;
        self.flat(Rect(0, 0, self.layout.w, self.layout.h), 0x99030910);
        self.block(r, 0x151e2a, 0x526273, 5);
        self.flat(Rect(x + 1, y + 1, w - 2, 46), 0x202b39);
        self.symbol(x + 20, y + 14, 20, icon, ICE);
        self.label(Rect(x + 50, y + 1, w - 108, 45), title, 18, FG, 600, false);
        let close = Rect(x + w - 46, y + 6, 34, 34);
        if l.hover == Hit::Cmd("dismiss") && close.contains(l.pos.0, l.pos.1) {
            self.block(close, 0x793837, 0x793837, 3)
        }
        self.symbol(close.0 + 8, close.1 + 8, 18, Icon::Close, FG);
        self.hits.push((close, Hit::Cmd("dismiss")));
        self.choices.push((close, Hit::Cmd("dismiss")));
        self.flat(Rect(x + 1, y + h - 54, w - 2, 53), 0x111a24);
        self.flat(Rect(x + 1, y + h - 54, w - 2, 1), 0x374351);
    }
    pub(super) fn page_bar(&mut self, p: &Page, r: Rect, count: usize, rows: usize) -> usize {
        self.max_page = count.saturating_sub(rows);
        let scroll = p.scroll.min(self.max_page);
        if self.max_page > 0 {
            let len = (r.3 * rows as i32 / count as i32).max(14);
            let off = ((r.3 - len) as i64 * scroll as i64 / self.max_page as i64) as i32;
            self.block(Rect(r.0 + 4, r.1 + off, 6, len), 0xa17d3e, 0xa17d3e, 3);
            self.hits.push((r, Hit::Cmd("pageScroll")));
        }
        scroll
    }
    pub(super) fn popup(&mut self, l: &State, p: &Page, items: Buttons) {
        let (w, h) = (self.layout.w, self.layout.h);
        let menu = p.kind == "actions";
        let import = p.kind == "importMenu";
        let dropdown = p.kind == "dropdown";
        let anchor = p.trigger.unwrap_or_else(|| {
            if p.data.is_array() {
                Rect(
                    p.data[0].as_i64().unwrap_or(0) as i32,
                    p.data[1].as_i64().unwrap_or(0) as i32,
                    0,
                    0,
                )
            } else if let Some((s, i)) = l.position() {
                self.hits
                    .iter()
                    .find(|(_, h)| *h == Hit::Item(s, i))
                    .map_or(Rect(w / 2, h / 2, 0, 0), |(r, _)| {
                        Rect(r.0 + 110, r.1, 0, r.3)
                    })
            } else {
                Rect(w / 2, h / 2, 0, 0)
            }
        });
        let split = |a: &Action| -> usize {
            match a.0 {
                "transfer" if matches!(txt(&a.1["op"]), "unsubscribe" | "cancel") => 2,
                "transfer" => 1,
                "removeLocal" => 2,
                "open" => 3,
                "confirmPreset" if a.1["op"] == "delete" => 3,
                "presets" => 1,
                _ => 0,
            }
        };
        let height = 12
            + items.len() as i32 * 32
            + items
                .windows(2)
                .filter(|v| split(&v[0].1) != split(&v[1].1))
                .count() as i32
                * 9;
        let width = if menu {
            242
        } else if dropdown {
            anchor.2.max(238)
        } else {
            230
        };
        let x = (if import || anchor.2 > 0 && !dropdown {
            anchor.0 + anchor.2 - width
        } else {
            anchor.0
        })
        .clamp(6, w - width - 6);
        let below = anchor.1 + anchor.3 + 3;
        let y = (if below + height + 5 > h {
            anchor.1 - height - 3
        } else {
            below
        })
        .clamp(5, h - height - 5);
        self.hits.clear();
        self.choices.clear();
        self.max_page = 0;
        self.hits.push((Rect(0, 0, w, h), Hit::Cmd("dismiss")));
        self.hits.push((Rect(x, y, width, height), Hit::None));
        for (offset, alpha) in [(5, 0x15000000), (3, 0x24000000), (1, 0x35000000)] {
            self.block(
                Rect(
                    x - offset,
                    y - offset + 3,
                    width + offset * 2,
                    height + offset * 2,
                ),
                alpha,
                alpha,
                6,
            )
        }
        self.block(Rect(x, y, width, height), 0x1c2837, 0x526273, 5);
        let mut top = y + 6;
        let mut previous = None;
        for (title, action) in items {
            let group = split(&action);
            if previous.is_some_and(|n| n != group) {
                self.flat(Rect(x + 11, top + 4, width - 22, 1), 0x39495b);
                top += 9
            }
            previous = Some(group);
            let danger = group == 2 && action.1["op"] != "cancel" || action.1["op"] == "delete";
            let icon = match action.0 {
                "transfer" => match txt(&action.1["op"]) {
                    "download" => Icon::Download,
                    "unsubscribe" => Icon::Trash,
                    "repair" => Icon::Reset,
                    "cancel" => Icon::Close,
                    _ => Icon::Plus,
                },
                "change" => match txt(&action.1["mode"]) {
                    "active" => Icon::Arrow,
                    "inactive" => Icon::Left,
                    "disabled" => Icon::Disable,
                    "pinned" => Icon::Pin,
                    _ => Icon::Reset,
                },
                "open" if action.1["action"] == "folder" => Icon::Folder,
                "open" => Icon::External,
                "removeLocal" => Icon::Trash,
                "import" => Icon::Files,
                "readSaves" => Icon::Save,
                "name" if action.1["op"] == "rename" => Icon::Edit,
                "name" => Icon::Copy,
                "presets" if action.1["op"] == "backup" => Icon::Backup,
                "presets" => Icon::Replace,
                "confirmPreset" if danger => Icon::Trash,
                "confirmPreset" => Icon::Arrow,
                "chooseValue" => match txt(&action.1) {
                    "add" => Icon::Plus,
                    "remove" => Icon::Minus,
                    "replace" => Icon::Replace,
                    _ => Icon::Check,
                },
                _ => Icon::Info,
            };
            let chosen = dropdown && p.data["current"] == action.1;
            let mode = dropdown && matches!(txt(&action.1), "add" | "replace" | "remove");
            let tone = if mode {
                super::preferences::mode_style(txt(&action.1)).2
            } else if danger {
                0xffac9f
            } else if chosen {
                ICE
            } else {
                DIM
            };
            let r = Rect(x + 5, top, width - 10, 32);
            let hot = l
                .cursor
                .map_or(r.contains(l.pos.0, l.pos.1), |i| i == self.choices.len());
            let hit = self.control(r, action);
            if hot {
                let fill = if danger {
                    0x62363b
                } else if l.press == hit {
                    0x274653
                } else {
                    0x34495f
                };
                self.block(r, fill, fill, 3)
            }
            if !dropdown || chosen || mode {
                self.symbol(x + 15, top + 8, 16, icon, tone)
            }
            self.label(
                Rect(x + 41, top, width - 49, 32),
                title,
                14,
                if danger || chosen { tone } else { FG },
                if chosen { 600 } else { 400 },
                false,
            );
            top += 32;
        }
    }
}
