use super::*;
use crate::{icons::Icon, library::Board, presets::config_mod};
use std::collections::BTreeMap;
use std::fmt::Write;

mod values;
use values::Field;

pub const ROW: i32 = 30;

struct Change {
    id: usize,
    key: String,
    fields: Vec<Field>,
    risk: String,
    default: bool,
    use_new: bool,
}

struct File {
    name: String,
    title: String,
    changes: Vec<Change>,
    visible: Vec<usize>,
    risks: usize,
}

impl File {
    fn choice(&self) -> &'static str {
        if self.changes.iter().all(|c| c.use_new) {
            "Ferny"
        } else if self.changes.iter().all(|c| !c.use_new) {
            "Mine"
        } else if self.changes.iter().all(|c| c.use_new == c.default) {
            "Merge"
        } else {
            "Custom"
        }
    }
}

pub struct Review {
    files: Vec<File>,
    visible: Vec<usize>,
    file: usize,
    value: usize,
    pub scroll: [usize; 2],
    pub comparing: bool,
    builtin: bool,
    risk_only: bool,
    risks: usize,
    total: usize,
}

impl Change {
    fn detail(&self, compare: bool) -> String {
        let mut text = String::new();
        for field in &self.fields {
            if !text.is_empty() {
                text.push_str("\n\n");
            }
            writeln!(text, "{}", field.key).unwrap();
            if !compare {
                writeln!(text, "Previous     {}", field.old).unwrap();
            }
            write!(
                text,
                "Mine           {}\nFerny          {}",
                field.mine, field.ferny
            )
            .unwrap();
        }
        text
    }
}

impl Review {
    pub fn new(board: &Board, data: &mut Value) -> Self {
        let comparing = data["op"] == "reconcile";
        let mut grouped = BTreeMap::<String, Vec<Change>>::new();
        let changes = data["changes"].take();
        for c in arr(&changes) {
            let default = c["useNew"] == true;
            let fields = values::fields(c, comparing, data["known"] != false);
            let key = if fields.len() == 1 {
                fields[0].key.clone()
            } else {
                format!("{}  (+{} more)", fields[0].key, fields.len() - 1)
            };
            grouped
                .entry(txt(&c["file"]).into())
                .or_default()
                .push(Change {
                    id: c["id"].as_u64().unwrap() as usize,
                    key,
                    fields,
                    risk: if comparing {
                        String::new()
                    } else {
                        txt(&c["risk"]).into()
                    },
                    default,
                    use_new: default,
                })
        }
        let mut counts = BTreeMap::new();
        for file in grouped.keys() {
            *counts.entry(config_mod(file).0.to_owned()).or_insert(0) += 1;
        }
        let mut files = Vec::new();
        for (name, mut changes) in grouped {
            let (id, handle) = config_mod(&name);
            let title = match board
                .find(id)
                .or_else(|_| board.find(&format!("folder:{id}")))
            {
                Ok(r) if !r.meta.name.is_empty() => {
                    if counts[id] > 1 {
                        format!("{} · {handle}", r.meta.name)
                    } else {
                        r.meta.name.clone()
                    }
                }
                _ => handle.to_owned(),
            };
            changes.sort_by_key(|c| c.risk.is_empty());
            let risks = changes.iter().take_while(|c| !c.risk.is_empty()).count();
            files.push(File {
                name,
                title,
                changes,
                risks,
                visible: vec![],
            });
        }
        files.sort_by_cached_key(|f| (f.risks == 0, f.title.to_lowercase()));
        let mut review = Self {
            risks: files.iter().map(|f| f.risks).sum(),
            total: arr(&changes).len(),
            files,
            comparing,
            builtin: data["name"] == STOCK,
            visible: vec![],
            file: 0,
            value: 0,
            scroll: [0; 2],
            risk_only: false,
        };
        review.filter("");
        review
    }

    pub fn filter(&mut self, query: &str) {
        let needle = query.trim().to_lowercase();
        self.visible.clear();
        for (i, file) in self.files.iter_mut().enumerate() {
            let all = needle.is_empty()
                || file.name.to_lowercase().contains(&needle)
                || file.title.to_lowercase().contains(&needle);
            file.visible.clear();
            for (j, c) in file.changes.iter().enumerate() {
                if (!self.risk_only || !c.risk.is_empty())
                    && (all || c.fields.iter().any(|f| f.matches(&needle)))
                {
                    file.visible.push(j)
                }
            }
            if !file.visible.is_empty() {
                self.visible.push(i)
            }
        }
        self.file = 0;
        self.value = 0;
        self.scroll = [0; 2];
    }

    fn current(&self) -> Option<&File> {
        self.visible.get(self.file).map(|&i| &self.files[i])
    }

    fn all(&self) -> impl Iterator<Item = &Change> {
        self.files.iter().flat_map(|f| &f.changes)
    }

    pub fn accessible_label(&self, op: &str, value: &Value) -> Option<String> {
        let index = value.as_u64()? as usize;
        if op == "reviewFile" {
            let f = self.files.get(*self.visible.get(index)?)?;
            return Some(format!("{} · {} · {}", f.title, f.name, f.choice()));
        }
        let f = self.current()?;
        let c = f.changes.get(*f.visible.get(index)?)?;
        let action = if op == "reviewToggle" {
            "Switch"
        } else {
            "Select"
        };
        let choice = if c.use_new { "Ferny" } else { "Mine" };
        Some(format!("{action} {} · Use {choice}", c.key))
    }

    pub fn selected(&self) -> Vec<usize> {
        self.all().filter(|c| c.use_new).map(|c| c.id).collect()
    }

    pub fn fork(&self, n: usize) -> bool {
        self.comparing && self.builtin && n < self.total
    }

    pub fn action(&mut self, op: &str, v: &Value, query: &str) {
        let index = v.as_u64().unwrap_or(0) as usize;
        match op {
            "reviewRisk" => {
                self.risk_only = !self.risk_only;
                self.filter(query)
            }
            "reviewFile" if index < self.visible.len() => {
                self.file = index;
                self.value = 0;
                self.scroll[1] = 0;
            }
            "reviewValue" | "reviewToggle" => {
                let Some(&i) = self.visible.get(self.file) else {
                    return;
                };
                let f = &mut self.files[i];
                let row = if v.is_null() { self.value } else { index };
                if let Some(&j) = f.visible.get(row) {
                    self.value = row;
                    if op == "reviewToggle" {
                        f.changes[j].use_new ^= true;
                    }
                }
            }
            "reviewChoose" => {
                for (i, f) in self.files.iter_mut().enumerate() {
                    if v["all"] == true || self.visible.get(self.file) == Some(&i) {
                        for c in &mut f.changes {
                            c.use_new = v["useNew"].as_bool().unwrap_or(c.default)
                        }
                    }
                }
            }
            _ => (),
        }
    }

    pub fn navigate(&mut self, key: &str, panes: &[Rect; 2]) -> bool {
        if key == " " || key == "Enter" {
            self.action("reviewToggle", &Value::Null, "");
            return true;
        }
        let side = match key {
            "Left" | "Right" => 0,
            "Up" | "Down" | "PageUp" | "PageDown" | "Home" | "End" => 1,
            _ => return false,
        };
        let Some(f) = self.current() else { return true };
        let (index, len) = if side == 0 {
            (self.file, self.visible.len())
        } else {
            (self.value, f.visible.len())
        };
        let rows = (panes[side].3 / ROW).max(1) as usize;
        let next = match key {
            "Home" => 0,
            "End" => len - 1,
            "PageUp" => index.saturating_sub(rows),
            "PageDown" => index + rows,
            "Up" | "Left" => index.saturating_sub(1),
            _ => index + 1,
        }
        .min(len - 1);
        if next != index {
            self.action(
                if side == 0 {
                    "reviewFile"
                } else {
                    "reviewValue"
                },
                &json!(next),
                "",
            );
        }
        self.scroll[side] = self.scroll[side]
            .min(next)
            .max((next + 1).saturating_sub(rows));
        true
    }
}

fn choose(all: bool, use_new: Option<bool>) -> Action {
    Action("reviewChoose", json!({"all":all, "useNew":use_new}))
}

impl Scene {
    fn review_bar(
        &mut self,
        l: &State,
        review: &Review,
        pane: usize,
        r: Rect,
        count: usize,
    ) -> usize {
        let rows = r.3 / ROW;
        let track = Rect(r.0, r.1, r.2, rows * ROW);
        self.layout.review_tables[pane] = track;
        let max = count.saturating_sub(rows as usize);
        self.layout.max[pane] = max as i32 * ROW;
        let start = review.scroll[pane].min(max);
        if max > 0 {
            let len = thumb_size(self.layout.max[pane], track.3);
            let off = (track.3 - len) as usize * start / max;
            let x = r.0 + r.2 - 12;
            let hit = Hit::Scroll(pane);
            let color = if l.hover == hit { GOLD } else { 0x8293a5 };
            self.block(Rect(x + 3, r.1 + off as i32, 6, len), color, color, 3);
            self.hits.push((Rect(x, r.1, 12, track.3), hit))
        }
        start
    }

    fn review_row(&mut self, l: &State, r: Rect, chosen: bool, action: Action) {
        let hit = self.control(r, action);
        let fill = if chosen {
            0x263c50
        } else if hit == l.hover {
            0x213041
        } else {
            0x172230
        };
        self.flat(Rect(r.0, r.1, r.2, r.3 - 1), fill);
        if chosen {
            self.flat(Rect(r.0, r.1, 3, r.3 - 1), ICE)
        }
    }

    pub(super) fn review(&mut self, l: &State, p: &Page) {
        let review = p.review.as_ref().unwrap();
        let compare = review.comparing;
        let w = (self.layout.w - 32).min(1120);
        let h = (self.layout.h - 30).min(690);
        let (x, y) = ((self.layout.w - w) / 2, (self.layout.h - h) / 2);
        let left = x + 18;
        let right = x + w - 18;
        let foot = y + h - 54;
        let title = if compare {
            "Reconcile settings"
        } else {
            "Review Ferny’s configs"
        };
        self.frame(l, Rect(x, y, w, h), title, Icon::Replace);
        let d = &p.data;
        let previous = txt(&d["previous"]);
        let from = if !compare && !previous.is_empty() {
            format!("v{previous} → ")
        } else {
            String::new()
        };
        self.label(
            Rect(left, y + 52, w - 36, 27),
            format!(
                "Ferny’s configs   {from}v{}     ·     {}",
                txt(&d["version"]),
                txt(&d["name"])
            ),
            16,
            FG,
            600,
            false,
        );
        let toolbar = y + if compare { 88 } else { 110 };
        if !compare {
            self.text(Rect(left,y+78,w-36,22), if review.total == 0 {
                "Your settings already match. Apply to prevent Auto Mod Config from importing again."
            } else if d["known"] == false {
                "No previous release saved. Unknown differences stay yours unless you choose Ferny’s value."
            } else {"Merge keeps your conflicting values and applies the rest. Settings Ferny didn’t change stay yours."},14,DIM);
        }
        let mut bulk = vec![];
        if !compare {
            bulk.push(btn("Merge all", choose(true, None)))
        }
        bulk.push(btn("Use all Ferny’s changes", choose(true, Some(true))));
        bulk.push(btn("Keep all mine", choose(true, Some(false))));
        let available = self.controls(l, Rect(left, toolbar, w - 36, 34), &bulk, false);
        let risk_width = if review.risks > 0 { 205 } else { 0 };
        self.text(Rect(left, toolbar, 132, 32), "Find mod or setting", 14, DIM);
        self.layout.input = Rect(
            left + 132,
            toolbar + 1,
            (available - 144 - risk_width).min(230),
            31,
        );
        if review.risks > 0 {
            self.tick_box(
                l,
                Rect(left + available - risk_width, toolbar, risk_width, 32),
                &format!("Needs attention ({})", review.risks),
                review.risk_only,
                cmd("reviewRisk"),
            );
        }
        let top = toolbar + 45;
        let bottom = foot - 12;
        let fw = (w * 29 / 100).min(326);
        let rx = left + fw + 14;
        let rw = right - rx;
        self.review_files(l, review, Rect(left, top, fw, bottom - top));
        self.review_values(l, review, Rect(rx, top, rw, bottom - top));
        self.review_footer(l, p, review, Rect(left, foot, w - 36, 54));
    }

    fn review_files(&mut self, l: &State, review: &Review, area: Rect) {
        let Rect(left, top, fw, height) = area;
        let compare = review.comparing;
        self.flat(area, 0x101926);
        self.flat(Rect(left, top, fw, ROW), 0x253344);
        let file_cols = [(10, fw - 129), (fw - 119, 48), (fw - 71, 68)];
        for ((dx, width), label) in file_cols.into_iter().zip([
            "Mod or file",
            if compare { "Diffs" } else { "Risk" },
            "Choice",
        ]) {
            self.label(Rect(left + dx, top, width, ROW), label, 14, DIM, 600, false);
        }
        let files = Rect(left, top + ROW, fw, height - ROW);
        let start = self.review_bar(l, review, 0, files, review.visible.len());
        for (n, &index) in review
            .visible
            .iter()
            .enumerate()
            .skip(start)
            .take((files.3 / ROW) as usize)
        {
            let f = &review.files[index];
            let row = files.1 + (n - start) as i32 * ROW;
            self.review_row(
                l,
                Rect(left, row, fw - 12, ROW),
                review.file == n,
                Action("reviewFile", json!(n)),
            );
            let number = if compare {
                f.changes.len().to_string()
            } else if f.risks > 0 {
                f.risks.to_string()
            } else {
                String::new()
            };
            let tone = if f.risks > 0 { GOLD } else { FG };
            for ((dx, width), text) in
                file_cols
                    .into_iter()
                    .zip([f.title.as_str(), &number, f.choice()])
            {
                self.text(
                    Rect(left + dx, row, width - 3, ROW),
                    text,
                    14,
                    if text == "Ferny" { ICE } else { tone },
                );
            }
        }
    }

    fn review_values(&mut self, l: &State, review: &Review, area: Rect) {
        let Rect(rx, top, rw, height) = area;
        let bottom = top + height;
        let right = rx + rw;
        let compare = review.comparing;
        if let Some(f) = review.current() {
            self.text(Rect(rx, top, rw, 24), &f.name, 14, GOLD);
            let mut local = vec![];
            if !compare {
                local.push(btn("Merge", choose(false, None)))
            }
            local.push(btn("Keep mine", choose(false, Some(false))));
            local.push(btn("Use Ferny’s changes", choose(false, Some(true))));
            self.text(Rect(rx, top + 28, 72, 34), "This file", 14, DIM);
            self.controls(
                l,
                Rect(rx + 72, top + 28, if compare { 306 } else { 388 }, 34),
                &local,
                true,
            );
            let head = top + 71;
            let detail = bottom - if height < 400 { 88 } else { 105 };
            let table = Rect(rx, head + ROW, rw, detail - 44 - head - ROW);
            self.flat(Rect(rx, head, rw, ROW + table.3), 0x101926);
            self.flat(Rect(rx, head, rw, ROW), 0x253344);
            let value_width = if compare {
                (rw - 96) / 4
            } else {
                (rw - 166) / 5
            };
            let key_width = rw
                - 88
                - if compare {
                    2 * value_width
                } else {
                    3 * value_width + 78
                };
            let mut cols = vec![("Setting", key_width)];
            if !compare {
                cols.push(("Previous", value_width))
            }
            cols.extend([("Mine", value_width), ("Ferny", value_width)]);
            if !compare {
                cols.push(("Risk", 78))
            }
            cols.push(("Use", 68));
            let mut cx = rx + 10;
            for &(label, width) in &cols {
                self.label(Rect(cx, head, width, ROW), label, 14, DIM, 600, false);
                cx += width;
            }
            let start = self.review_bar(l, review, 1, table, f.visible.len());
            for (n, &j) in f
                .visible
                .iter()
                .enumerate()
                .skip(start)
                .take((table.3 / ROW) as usize)
            {
                let row = table.1 + (n - start) as i32 * ROW;
                let c = &f.changes[j];
                self.review_row(
                    l,
                    Rect(rx, row, rw - 12, ROW),
                    n == review.value,
                    Action("reviewValue", json!(n)),
                );
                let mut cx = rx + 10;
                for &(col, width) in &cols {
                    let text = match col {
                        "Setting" => &c.key,
                        "Previous" => &c.fields[0].old,
                        "Mine" => &c.fields[0].mine,
                        "Ferny" => &c.fields[0].ferny,
                        "Risk" => &c.risk,
                        _ => {
                            if c.use_new {
                                "Ferny"
                            } else {
                                "Mine"
                            }
                        }
                    };
                    let tone = if col == "Use" && c.use_new {
                        ICE
                    } else if !c.risk.is_empty() {
                        GOLD
                    } else {
                        FG
                    };
                    let r = Rect(cx, row, width - 6, ROW);
                    if col == "Use" {
                        let hit = self.control(r, Action("reviewToggle", json!(n)));
                        if hit == l.hover {
                            self.flat(Rect(cx - 4, row + 2, width - 6, ROW - 5), 0x375363)
                        }
                        self.symbol(cx + 40, row + 8, 14, Icon::Replace, ICE);
                    }
                    self.text(
                        r,
                        text.chars()
                            .take(90)
                            .collect::<String>()
                            .replace(['\n', '\r'], " "),
                        14,
                        tone,
                    );
                    cx += width;
                }
            }
            let c = &f.changes[f.visible[review.value]];
            let hint = if c.fields.len() > 1 {
                format!(
                    "These {} settings switch together. Scroll below to see all.",
                    c.fields.len()
                )
            } else {
                "Double-click a setting or press Space to switch.".into()
            };
            self.text(Rect(rx, detail - 39, rw - 205, 33), hint, 13, DIM);
            self.tool(
                l,
                Rect(right - 198, detail - 39, 198, 32),
                "Switch selected value",
                Icon::Replace,
                cmd("reviewToggle"),
            );
            self.flat(Rect(rx, detail, rw, bottom - detail), 0x101926);
            self.layout.review_detail = (
                Rect(rx + 10, detail + 6, rw - 16, bottom - detail - 12),
                c.detail(compare),
            );
        } else {
            self.text(
                Rect(rx, top, rw, 32),
                if review.total == 0 {
                    "No differences."
                } else {
                    "No matching settings."
                },
                15,
                DIM,
            )
        }
    }

    fn review_footer(&mut self, l: &State, p: &Page, review: &Review, area: Rect) {
        let Rect(left, foot, width, _) = area;
        let right = left + width;
        let compare = review.comparing;
        let n = review.all().filter(|c| c.use_new).count();
        let overwrite = review
            .all()
            .filter(|c| c.use_new && !c.risk.is_empty())
            .count();
        let summary = if compare {
            if review.total == 1 {
                if n == 1 {
                    "This setting will use Ferny’s value."
                } else {
                    "This setting will keep your value."
                }
                .to_owned()
            } else {
                format!(
                    "{n} of {} differences will use Ferny’s values",
                    review.total
                )
            }
        } else {
            let change = if n == 1 { "change" } else { "changes" };
            let value = if overwrite == 1 { "value" } else { "values" };
            format!("{n} {change}   ·   {overwrite} personal or unknown {value} replaced")
        };
        let fork = review.fork(n);
        let (label, apply_width) = if p.flags["launch"] == true {
            ("Apply and play", 156)
        } else if fork {
            (SAVE_PRESET, SAVE_PRESET_WIDTH)
        } else {
            ("Apply choices", 156)
        };
        let apply = Rect(right - apply_width, foot + 10, apply_width, 34);
        let cancel = Rect(apply.0 - 110, foot + 10, 100, 34);
        let text_width = cancel.0 - left - 18;
        let note = if fork {
            "A custom mix needs a personal preset."
        } else {
            "A backup will be saved before applying."
        };
        self.label(
            Rect(left, foot + 5, text_width, 22),
            summary,
            14,
            if overwrite > 0 { GOLD } else { FG },
            600,
            false,
        );
        self.text(
            Rect(left, foot + 26, text_width, 21),
            if l.message.is_empty() {
                note
            } else {
                &l.message
            },
            13,
            DIM,
        );
        self.tool(l, cancel, "Cancel", Icon::Close, cmd("dismiss"));
        if compare && n == 0 || !l.busy.is_empty() {
            self.block(apply, 0x232d39, 0x46515b, 3);
            self.label(apply, label, 14, 0x91a0ad, 400, true)
        } else {
            self.tool(l, apply, label, Icon::Check, cmd("applyReview"))
        }
    }
}
