use super::*;
use crate::icons::Icon;

pub(crate) fn has_preset_menu(l: &State, name: &str) -> bool {
    name != STOCK
        || name == l.packs["active"]
        || l.board
            .iter()
            .any(|r| r.installed && r.meta.package == "ferny.modconfigs")
}
pub(super) fn preset_actions(l: &State, name: &str) -> Buttons {
    let active = name == l.packs["active"];
    let personal = name != STOCK;
    let has = |id: &str| l.board.iter().any(|r| r.installed && r.meta.package == id);
    let ferny = has("ferny.modconfigs");
    let confirm = |op: &str| Action("confirmPreset", json!({"op":op,"name":name}));
    let edit = |op: &str| Action("name", json!({"op":op,"name":name}));
    let mut items = vec![];
    if !active && (personal || ferny) {
        items.push(btn("Switch to preset…", confirm("switch")))
    }
    if personal {
        items.push(btn("Rename…", edit("rename")))
    }
    if personal || active {
        items.push(btn("Duplicate…", edit("duplicate")));
        items.push(btn("Back up", preset("backup", name)));
        if ferny {
            if !active || l.comparison["count"] != 0 {
                items.push(btn("Reconcile with Ferny…", preset("reconcile", name)));
            }
            if active && personal && has("garethp.modlistconfigurator") {
                items.push(btn("Review update", preset("review", name)))
            }
        }
    }
    if !active && personal {
        items.push(btn("Delete…", confirm("delete")))
    }
    items
}
impl Scene {
    pub(super) fn manager(&mut self, l: &State, p: &Page) {
        let w = 900.min(self.layout.w - 42);
        let h = 500.min(self.layout.h - 40);
        let (x, y) = ((self.layout.w - w) / 2, (self.layout.h - h) / 2);
        let left = x + 21;
        let width = w - 42;
        let right = left + width;
        let foot = y + h - 54;
        self.frame(l, Rect(x, y, w, h), "Manage Configs", Icon::Settings);
        let active = txt(&l.packs["active"]);
        let backups = p.flags["backups"] == true;
        let save_x = right - SAVE_PRESET_WIDTH;
        let backups_x = save_x - 9 - 134;
        self.symbol(left + 1, y + 70, 20, Icon::Check, ICE);
        self.text(Rect(left + 30, y + 54, 210, 22), "Active preset", 13, DIM);
        self.label(
            Rect(left + 30, y + 75, backups_x - left - 42, 27),
            active,
            18,
            FG,
            600,
            false,
        );
        self.tool(
            l,
            Rect(backups_x, y + 62, 134, 35),
            if backups { "Presets" } else { "Backups" },
            if backups { Icon::Layers } else { Icon::Backup },
            flag("backups"),
        );
        self.tool(
            l,
            Rect(save_x, y + 62, SAVE_PRESET_WIDTH, 35),
            SAVE_PRESET,
            Icon::Plus,
            cmd("newConfig"),
        );
        let top = y + 113;
        let rh = 46;
        let rows = ((foot - top - 73) / rh) as usize;
        let start = top + 32;
        let mut names = strings(&l.packs[if backups { "backups" } else { "names" }]);
        if !backups {
            names.sort_by_key(|name| name != active)
        }
        let scroll = self.page_bar(
            p,
            Rect(right + 2, start, 14, rows as i32 * rh),
            names.len(),
            rows,
        );
        self.flat(Rect(left, top, width, 32), 0x253344);
        let mut note = String::new();
        let mut mismatch = String::new();
        let mut action_left = right;
        if backups {
            self.label(
                Rect(left + 14, top, width - 28, 32),
                "Recent backups",
                14,
                FG,
                600,
                false,
            );
            if names.is_empty() {
                self.symbol(x + w / 2 - 16, start + 65, 32, Icon::Backup, DIM);
                self.label(
                    Rect(left, start + 108, width, 30),
                    "No backups yet",
                    16,
                    FG,
                    600,
                    true,
                );
                self.label(
                    Rect(left, start + 139, width, 26),
                    "Choose Back up from a preset’s menu to save a copy.",
                    14,
                    DIM,
                    400,
                    true,
                );
            }
            for (i, name) in names.iter().skip(scroll).take(rows).enumerate() {
                let row = start + i as i32 * rh;
                self.symbol(left + 14, row + 14, 18, Icon::History, DIM);
                self.text(Rect(left + 45, row, width - 182, rh), name, 14, FG);
                if active != STOCK {
                    self.tool(
                        l,
                        Rect(right - 8 - 116, row + 7, 116, 32),
                        "Restore…",
                        Icon::Reset,
                        Action("confirmPreset", json!({"op":"restore","name":name})),
                    )
                }
                self.flat(Rect(left, row + rh - 1, width, 1), 0x2a394a)
            }
            note = if active == STOCK {
                "Switch to a personal preset to restore a backup.".into()
            } else {
                format!("Restoring a backup replaces the settings in {active}.")
            };
            action_left -= 154;
            self.tool(
                l,
                Rect(action_left, foot + 10, 154, 34),
                "Open folder",
                Icon::Folder,
                preset("folder", ""),
            )
        } else {
            let selected = txt(&p.data);
            for (offset, len, title) in [
                (14, width - 458, "Preset"),
                (width - 444, 112, "Type"),
                (width - 332, 116, "Version"),
                (width - 216, 164, "Last saved"),
            ] {
                self.label(
                    Rect(left + offset, top, len, 32),
                    title,
                    14,
                    DIM,
                    600,
                    false,
                )
            }
            for (i, name) in names.iter().skip(scroll).take(rows).enumerate() {
                let row = start + i as i32 * rh;
                let meta = &l.packs["metadata"][name];
                let live = name == active;
                let builtin = name == STOCK;
                let chosen = name == selected;
                let hit = self.control(Rect(left, row, width, rh), Action("choose", json!(name)));
                self.flat(
                    Rect(left, row, width, rh - 1),
                    if chosen {
                        0x263c50
                    } else if l.hover == hit {
                        0x213041
                    } else if i % 2 == 0 {
                        0x192635
                    } else {
                        0x172230
                    },
                );
                if chosen {
                    self.flat(Rect(left, row, 3, rh - 1), ICE)
                }
                self.symbol(
                    left + 13,
                    row + 13,
                    19,
                    if builtin { Icon::Box } else { Icon::Files },
                    if live { ICE } else { DIM },
                );
                self.label(
                    Rect(left + 43, row, width - 496 - if live { 82 } else { 0 }, rh),
                    name,
                    15,
                    FG,
                    if chosen { 600 } else { 400 },
                    false,
                );
                if live {
                    let tag = Rect(right - 530, row + 11, 68, 24);
                    self.block(tag, 0x204a40, 0x396b5b, 12);
                    self.label(tag, "Active", 13, 0xa6e6bc, 600, true)
                }
                self.text(
                    Rect(right - 444, row, 110, rh),
                    if builtin { "Built-in" } else { "Personal" },
                    14,
                    DIM,
                );
                let version = if builtin && !live {
                    txt(&l.comparison["version"])
                } else {
                    txt(&meta["version"])
                };
                self.text(
                    Rect(right - 332, row, 114, rh),
                    if version.is_empty() { "—" } else { version },
                    14,
                    DIM,
                );
                self.text(
                    Rect(right - 216, row, 162, rh),
                    if live {
                        "Live settings".into()
                    } else {
                        shown_value(&meta["saved"])
                    },
                    14,
                    DIM,
                );
                if has_preset_menu(l, name) {
                    let r = Rect(right - 44, row + 7, 36, 32);
                    let more = self.control(r, Action("configMenu", json!(name)));
                    if more == l.hover {
                        self.block(r, 0x3d556e, 0x3d556e, 4)
                    }
                    self.label(Rect(r.0, r.1 - 5, r.2, r.3), "…", 20, FG, 600, true);
                }
            }
            if !l.comparison.is_null() {
                let c = &l.comparison;
                note = c["error"].as_str().map(str::to_owned).unwrap_or_else(|| {
                    let count = &c["count"];
                    let mods = &c["mods"];
                    if count == 0 {
                        return format!(
                            "Ferny’s Configs {}    ·    No config mismatches",
                            txt(&c["version"])
                        );
                    }
                    let noun = if count == 1 { "mismatch" } else { "mismatches" };
                    let unit = if mods == 1 { "mod" } else { "mods" };
                    mismatch = format!("{count} config {noun} in {mods} {unit}");
                    format!("Ferny’s Configs {}    ·", txt(&c["version"]))
                });
            }
            if !selected.is_empty() {
                let actions = preset_actions(l, selected);
                let has_review = actions.iter().any(|(_, a)| a.1["op"] == "review");
                for (title, action) in actions.into_iter().rev() {
                    let (icon, len) = match txt(&action.1["op"]) {
                        "switch" => (Icon::Arrow, 165),
                        "backup" if selected == active && !has_review => (Icon::Backup, 117),
                        "review" => (Icon::Search, 152),
                        "reconcile" => (Icon::Replace, 199),
                        _ => continue,
                    };
                    action_left -= len;
                    self.tool(
                        l,
                        Rect(action_left, foot + 10, len, 34),
                        &title,
                        icon,
                        action,
                    );
                    action_left -= 9
                }
                if action_left == right && selected == STOCK {
                    note = "Install Ferny’s Configs to switch to this preset.".into()
                }
            }
        }
        if !note.is_empty() {
            self.symbol(left + 2, foot - 29, 17, Icon::Info, ICE);
            let span = if mismatch.is_empty() {
                width - 34
            } else {
                128 + 8 * txt(&l.comparison["version"]).chars().count().min(30) as i32
            };
            self.text(Rect(left + 28, foot - 38, span, 35), note, 14, DIM);
            if !mismatch.is_empty() {
                self.label(
                    Rect(left + 28 + span, foot - 38, width - span - 34, 35),
                    mismatch,
                    14,
                    0xff7777,
                    600,
                    false,
                )
            }
        }
        self.text(
            Rect(left, foot + 9, action_left - left - 8, 36),
            l.message().unwrap_or(if backups {
                ""
            } else {
                "Right-click a preset for more actions."
            }),
            14,
            DIM,
        );
    }
}
