use super::*;
use crate::icons::Icon;
pub(super) fn mode_style(mode: &str) -> (&'static str, Icon, u32, u32) {
    match mode {
        "replace" => ("Replace", Icon::Replace, 0x96ceff, 0x20394e),
        "remove" => ("Remove", Icon::Minus, 0xffab9e, 0x432c34),
        _ => ("Add", Icon::Plus, 0x93ddb1, 0x203d36),
    }
}
impl Scene {
    fn section(&mut self, x: i32, y: i32, w: i32, name: &str) {
        self.label(Rect(x, y, w, 28), name, 16, GOLD, 600, false);
        let start = name.chars().count() as i32 * 8 + 20;
        self.flat(Rect(x + start, y + 15, w - start, 1), 0x374553)
    }
    fn preference(&mut self, l: &State, r: Rect, key: &str, label: &str) {
        let on = l.opt(key);
        self.tick_box(l, r, label, on, option(key, json!(!on)))
    }
    pub(super) fn tick_box(&mut self, l: &State, r: Rect, label: &str, on: bool, a: Action) {
        let hit = self.control(r, a);
        if hit == l.hover {
            self.block(r, 0x212f3f, 0x212f3f, 3)
        }
        let box_r = Rect(r.0 + 3, r.1 + (r.3 - 17) / 2, 17, 17);
        self.block(
            box_r,
            if on { ICE } else { 0x101926 },
            if on {
                ICE
            } else if l.hover == hit {
                0xd4e1eb
            } else {
                0x788c9f
            },
            3,
        );
        if on {
            self.symbol(box_r.0 + 1, box_r.1 + 1, 15, Icon::Check, 0x0e2734)
        }
        self.text(Rect(r.0 + 31, r.1, r.2 - 35, r.3), label, 15, FG)
    }
    fn picker(&mut self, l: &State, r: Rect, key: &str, value: &str, id: &str) {
        let mode = matches!(key, "mode" | "link");
        let (name, icon, tone, fill) = mode_style(value);
        let a = Action("dropdown", json!({"key":key,"id":id,"current":value}));
        let hit = self.control(r, a);
        let text = match value {
            _ if key == "panel" && value.is_empty() => "Open on selection",
            _ if key == "side" && value.is_empty() => "Right",
            "left" => "Left",
            "right" => "Right",
            "open" => "Open on startup",
            "auto" => "Open on selection",
            "closed" => "Keep closed",
            _ => name,
        };
        self.block(
            r,
            if mode { fill } else { 0x101926 },
            if l.hover == hit {
                ICE
            } else if mode {
                tone
            } else {
                0x506376
            },
            3,
        );
        if mode {
            self.symbol(r.0 + 8, r.1 + (r.3 - 16) / 2, 16, icon, tone)
        }
        let pad = if mode { 30 } else { 12 };
        self.label(
            Rect(r.0 + pad, r.1, r.2 - pad - 21, r.3),
            text,
            14,
            if mode { tone } else { FG },
            500,
            false,
        );
        self.image(Rect(r.0 + r.2 - 17, r.1 + r.3 / 2 - 2, 8, 6), Art::SortDown);
    }
    pub(super) fn preferences(&mut self, l: &State, p: &Page) {
        let w = 790;
        let h = 596.min(self.layout.h * 94 / 100);
        let x = (self.layout.w - w) / 2;
        let y = (self.layout.h - h) / 2;
        self.frame(l, Rect(x, y, w, h), "Settings", Icon::Settings);
        let tw = (w - 2) / 4;
        for (i, (title, icon)) in TABS
            .iter()
            .zip([Icon::Settings, Icon::Folder, Icon::Layers, Icon::Tools])
            .enumerate()
        {
            let r = Rect(x + 1 + i as i32 * tw, y + 46, tw, 44);
            let hit = self.control(r, Action("tab", json!(title)));
            let on = p.data == *title;
            self.flat(
                r,
                if on {
                    0x2b3c4f
                } else if l.hover == hit {
                    0x273749
                } else {
                    0x202b39
                },
            );
            self.flat(Rect(r.0, r.1 + 42, tw, 2), if on { GOLD } else { 0x344456 });
            let pad = (tw - 24 - title.chars().count() as i32 * 7) / 2;
            self.symbol(r.0 + pad, r.1 + 13, 17, icon, if on { GOLD } else { DIM });
            self.label(
                Rect(r.0 + pad + 25, r.1, tw - pad - 26, 42),
                title,
                15,
                if on { FG } else { DIM },
                if on { 600 } else { 400 },
                false,
            )
        }
        let left = x + 21;
        let width = w - 42;
        let top = y + 102;
        let foot = y + h - 54;
        let height = foot - top - 10;
        let opts = &l.fields["options"];
        let mut note = format!("Progression Launcher {}", txt(&l.fields["version"]));
        if l.board.skipped > 0 {
            note.push_str(&format!(
                "    ·    {} unreadable {}",
                l.board.skipped,
                if l.board.skipped == 1 {
                    "folder"
                } else {
                    "folders"
                }
            ))
        }
        match txt(&p.data) {
            "General" => {
                let rh = (height / 11).clamp(32, 38);
                self.section(left, top, width, "Updates and confirmations");
                let mut row = top + 30;
                for (key, label) in [
                    ("check_launcher", "Check for launcher updates on startup"),
                    ("check_pack", "Check for pack updates on startup"),
                    ("confirm_removal", "Confirm removal of mods"),
                ] {
                    self.preference(l, Rect(left, row, width, rh), key, label);
                    row += rh
                }
                self.section(left, row + 5, width, "Layout");
                row += 41;
                self.text(Rect(left + 3, row, 105, 34), "Mod details", 15, FG);
                self.picker(
                    l,
                    Rect(left + 110, row, 230, 34),
                    "panel",
                    txt(&opts["panel"]),
                    "",
                );
                self.text(Rect(left + 385, row, 104, 34), "Details side", 15, FG);
                self.picker(
                    l,
                    Rect(left + 487, row, width - 487, 34),
                    "side",
                    txt(&opts["side"]),
                    "",
                );
                row += 43;
                for (key, label) in [
                    ("spacious", "More spacing between mods in lists"),
                    ("activity", "Show activity on startup"),
                    ("configs_side", "Manage configs in a side panel"),
                ] {
                    self.preference(l, Rect(left, row, width, rh), key, label);
                    row += rh
                }
                if l.opt("configs_side") {
                    self.flat(Rect(left + 11, row + 4, 1, rh - 8), 0x46576a);
                    self.preference(
                        l,
                        Rect(left + 29, row, width - 29, rh),
                        "configs_open",
                        "Open config panel on startup",
                    )
                }
                self.tool(
                    l,
                    Rect(x + w - 250, foot + 10, 108, 34),
                    "Activity",
                    Icon::History,
                    cmd("activity"),
                );
            }
            "File locations" => {
                let rh = (height - 75) / 5;
                for (i, (k, title, icon)) in [
                    ("local", "Local Mods folder", Icon::Folder),
                    ("workshop", "Steam Workshop  ·  294100", Icon::Cloud),
                    ("config", "Game config  ·  ModsConfig.xml", Icon::Settings),
                    ("game", "RimWorld executable", Icon::Game),
                    ("steamcmd", "SteamCMD", Icon::Download),
                ]
                .into_iter()
                .enumerate()
                {
                    let row = top + rh * i as i32;
                    let mid = row + rh / 2;
                    let path = txt(&l.fields["paths"][k]);
                    let pick = |value: &str| Action("location", json!({"action":value}));
                    self.symbol(
                        left + 3,
                        mid - 10,
                        20,
                        icon,
                        if path.is_empty() && k != "game" {
                            GOLD
                        } else {
                            ICE
                        },
                    );
                    self.label(
                        Rect(left + 38, mid - 24, 360, 23),
                        title,
                        15,
                        FG,
                        600,
                        false,
                    );
                    let right = left + width - 106;
                    let mut end = right;
                    if k == "game" && !path.is_empty() {
                        end -= 168;
                        self.tool(
                            l,
                            Rect(end, mid - 16, 160, 33),
                            "Launch via Steam",
                            Icon::Cloud,
                            pick("steam"),
                        )
                    } else if k == "steamcmd" && path.is_empty() {
                        end -= 168;
                        self.tool(
                            l,
                            Rect(end, mid - 16, 160, 33),
                            "Install SteamCMD",
                            Icon::Download,
                            cmd("install"),
                        )
                    }
                    let label = if path.is_empty() {
                        if k == "game" {
                            "Start through Steam"
                        } else {
                            "Not located"
                        }
                    } else {
                        path
                    };
                    let available = end - left - 49;
                    let max = (available / 7) as usize;
                    let shortened = if label.chars().count() > max {
                        format!(
                            "{}…{}",
                            label.chars().take(14).collect::<String>(),
                            label
                                .chars()
                                .skip(label.chars().count() - max + 16)
                                .collect::<String>()
                        )
                    } else {
                        label.to_owned()
                    };
                    self.text(
                        Rect(left + 38, mid, available, 23),
                        shortened,
                        14,
                        if path.is_empty() && k != "game" {
                            GOLD
                        } else {
                            DIM
                        },
                    );
                    self.tool(
                        l,
                        Rect(right, mid - 16, 106, 33),
                        "Browse…",
                        Icon::Folder,
                        pick(k),
                    );
                    self.flat(Rect(left, row + rh - 1, width, 1), 0x303d4c)
                }
                let row = top + 5 * rh + 10;
                self.tool(
                    l,
                    Rect(left, row, 180, 34),
                    "Auto detect paths",
                    Icon::Search,
                    Action("location", json!({"action":"detect"})),
                );
                self.tool(
                    l,
                    Rect(left + width - 378, row, 185, 34),
                    "Open launcher data",
                    Icon::Folder,
                    open("data", ""),
                );
                self.tool(
                    l,
                    Rect(left + width - 185, row, 185, 34),
                    "Open game config",
                    Icon::Folder,
                    open("config", ""),
                );
                self.text(Rect(left,row+42,width,24),"For a standalone install, choose the game executable. Otherwise RimWorld starts through Steam.",14,DIM)
            }
            "Homebrew packs" => {
                let data = if l.draft.is_null() {
                    &l.fields
                } else {
                    &l.draft
                };
                self.label(
                    Rect(left, top, width, 26),
                    "Link a Steam collection",
                    16,
                    FG,
                    600,
                    false,
                );
                let row = top + 34;
                self.layout.input = Rect(left, row, width - 304, 31);
                self.picker(
                    l,
                    Rect(left + width - 295, row, 127, 31),
                    "link",
                    p.flags["mode"].as_str().unwrap_or("add"),
                    "",
                );
                self.tool(
                    l,
                    Rect(left + width - 159, row, 159, 31),
                    "Link collection",
                    Icon::Link,
                    cmd("link"),
                );
                self.text(
                    Rect(left, row + 39, width, 23),
                    "Replacement packs load first, then additions, then removals.",
                    14,
                    DIM,
                );
                let mut start = row + 73;
                if data["classicHome"] == true {
                    self.tool(
                        l,
                        Rect(left, start, 260, 32),
                        "Copy Homebrew packs from v1",
                        Icon::Copy,
                        Action("home", json!({"action":"classic"})),
                    );
                    start += 42
                }
                let packs = arr(&data["home"]);
                self.section(
                    left,
                    start,
                    width,
                    &format!("Linked collections   ·   {}", packs.len()),
                );
                start += 35;
                let rows = ((foot - start - 6) / 56).max(1) as usize;
                let scroll = self.page_bar(
                    p,
                    Rect(x + w - 18, start, 14, rows as i32 * 56),
                    packs.len(),
                    rows,
                );
                if packs.is_empty() {
                    self.symbol(x + w / 2 - 14, start + 18, 28, Icon::Layers, 0x8faabd);
                    self.label(
                        Rect(left, start + 52, width, 28),
                        "No collections linked",
                        16,
                        FG,
                        600,
                        true,
                    );
                    self.label(Rect(left,start+81,width,24),"Paste a Workshop collection URL or ID above and choose how it changes Progression.",14,DIM,400,true);
                }
                for (i, item) in packs.iter().skip(scroll).take(rows).enumerate() {
                    let y = start + i as i32 * 56;
                    let id = txt(&item["id"]);
                    let mode = txt(&item["mode"]);
                    let on = item["enabled"] == true;
                    let action = |action: &str| Action("home", json!({"action":action,"id":id}));
                    self.flat(
                        Rect(left, y, width, 52),
                        if on { 0x192636 } else { 0x131c28 },
                    );
                    self.flat(
                        Rect(left, y, 3, 52),
                        if on { mode_style(mode).2 } else { 0x495568 },
                    );
                    self.tick_box(
                        l,
                        Rect(left + 10, y, width - 334, 52),
                        "",
                        on,
                        action("toggle"),
                    );
                    self.label(
                        Rect(left + 42, y + 4, width - 370, 23),
                        txt(&item["title"]),
                        15,
                        if on { FG } else { DIM },
                        600,
                        false,
                    );
                    self.text(
                        Rect(left + 42, y + 26, width - 370, 20),
                        format!(
                            "{} {}   ·   {}",
                            item["count"],
                            if item["count"] == 1 { "mod" } else { "mods" },
                            if on { "Enabled" } else { "Disabled" }
                        ),
                        13,
                        DIM,
                    );
                    let right = left + width - 8;
                    self.picker(l, Rect(right - 314, y + 10, 110, 32), "mode", mode, id);
                    self.tool(
                        l,
                        Rect(right - 196, y + 10, 100, 32),
                        "Steam",
                        Icon::External,
                        open("workshop", id),
                    );
                    self.tool(
                        l,
                        Rect(right - 88, y + 10, 88, 32),
                        "Unlink",
                        Icon::Close,
                        action("remove"),
                    )
                }
                if !l.draft.is_null() {
                    note = "Changes will be applied when you close Settings.".into()
                }
            }
            _ => {
                let rh = (height / 11).clamp(32, 37);
                self.section(left, top, width, "Mod lists");
                self.preference(
                    l,
                    Rect(left, top + 28, width, rh),
                    "show_game_filter",
                    "Show Game / DLC filter",
                );
                let mut row = top + 34 + rh;
                self.section(left, row, width, "Downloads");
                row += 29;
                for (k, t) in [
                    ("auto_activate", "Save the active list after downloads"),
                    ("auto_update", "Update enabled local mods before launch"),
                    (
                        "fast",
                        "Offer experimental fast subscriptions   ·   Requires restarting Steam",
                    ),
                ] {
                    self.preference(l, Rect(left, row, width, rh), k, t);
                    row += rh;
                }
                row += 4;
                let workers = opts["workers"].as_u64().unwrap_or(4);
                self.text(
                    Rect(left + 3, row, 220, 32),
                    "Parallel SteamCMD downloads",
                    15,
                    FG,
                );
                self.tool(
                    l,
                    Rect(left + 222, row, 32, 32),
                    "",
                    Icon::Minus,
                    option("workers", json!(workers.saturating_sub(1).max(1))),
                );
                self.label(Rect(left + 254, row, 40, 32), workers, 15, FG, 600, true);
                self.tool(
                    l,
                    Rect(left + 294, row, 32, 32),
                    "",
                    Icon::Plus,
                    option("workers", json!((workers + 1).min(8))),
                );
                if l.fields["fastPending"] == true {
                    self.tool(
                        l,
                        Rect(left + 345, row, 132, 32),
                        "Finish import",
                        Icon::Check,
                        cmd("resume"),
                    )
                }
                self.tool(
                    l,
                    Rect(left + width - 255, row, 255, 32),
                    "Check local mods for updates",
                    Icon::Reset,
                    cmd("local"),
                );
                row += 44;
                self.section(left, row, width, "Pack exclusions");
                row += 28;
                self.text(
                    Rect(left + 3, row, width, 24),
                    "Skip an expansion and mods that depend on it. Saved pins are preserved.",
                    14,
                    DIM,
                );
                row += 26;
                self.preference(
                    l,
                    Rect(left, row, width / 3, rh),
                    "cosmetics",
                    "Exclude Cosmetics",
                );
                for (i, key) in strings(&l.fields["dlc"]).into_iter().enumerate() {
                    let mut ids = strings(&opts["excluded"]);
                    let on = ids.contains(&key);
                    if on {
                        ids.retain(|id| id != &key)
                    } else {
                        ids.push(key.clone())
                    }
                    let mut name = key.rsplit('.').next().unwrap_or_default().to_owned();
                    if let Some(c) = name.get_mut(..1) {
                        c.make_ascii_uppercase()
                    }
                    let j = i as i32 + 1;
                    self.tick_box(
                        l,
                        Rect(
                            left + width / 3 * (j % 3),
                            row + rh * (j / 3),
                            width / 3,
                            rh,
                        ),
                        &format!("Skip {name}"),
                        on,
                        option("excluded", json!(ids)),
                    )
                }
            }
        }
        self.text(
            Rect(left, foot + 9, width - 265, 35),
            if l.busy.is_empty() { &note } else { &l.message },
            13,
            if l.busy.is_empty() { DIM } else { GOLD },
        );
        self.tool(
            l,
            Rect(x + w - 133, foot + 10, 112, 34),
            "Releases",
            Icon::External,
            open("releases", ""),
        );
    }
}
