use crate::{engine::Reply, platform::valid_id, state::*};
use serde_json::{json, Value};
use std::time::Instant;
pub fn preset(op: &str, name: &str) -> Action {
    Action("presets", json!({"op":op,"name":name}))
}
pub fn transfer(op: &str, ids: &[String]) -> Action {
    Action("transfer", json!({"op":op,"ids":ids}))
}
pub fn mode(op: &str, ids: &[String]) -> Action {
    Action("change", json!({"mode":op,"ids":ids}))
}
fn task(name: &str) -> &'static str {
    match name {
        "download" => "download",
        "unsubscribe" => "unsubscribe",
        "repair" => "repair",
        "fast" => "fast",
        "subscribe" => "subscribe",
        _ => "cancel",
    }
}
pub fn delta(v: &Value) -> String {
    format!(
        "{} added · {} removed",
        arr(&v["added"]).len(),
        arr(&v["removed"]).len()
    )
}
fn label(op: &str) -> &'static str {
    match op {
        "boot" | "migrate" | "initialize" => "Preparing your launcher…",
        "refresh" => "Refreshing library…",
        "change" | "settings" => "Saving changes…",
        "save" => "Verifying load order…",
        "play" => "Preparing RimWorld…",
        "probe" => "Checking Steam…",
        "updates" => "Checking local mods…",
        "download" => "Downloading…",
        "subscribe" => "Subscribing…",
        "unsubscribe" => "Unsubscribing…",
        "repair" => "Repairing Steam copies…",
        "fast" | "resume" => "Preparing Workshop import…",
        "install" => "Installing SteamCMD…",
        "upgrade" => "Verifying launcher update…",
        "presets" => "Loading configs…",
        "saves" => "Reading saves…",
        _ => "Working…",
    }
}
impl State {
    pub fn ask(&mut self, title: &str, msg: impl Into<String>, buttons: Vec<(&str, Action)>) {
        let mut p = Page::new("confirm", json!({"title":title,"message":msg.into()}));
        p.buttons = buttons
            .into_iter()
            .map(|(s, a)| (s.to_owned(), a))
            .collect();
        self.push(p)
    }
    pub fn background(&mut self, op: &'static str) {
        if op == "probe" {
            self.checking = true
        }
        self.work.push((cmd(op), cmd("background")))
    }
    pub fn start(&mut self, a: Action, then: Action) {
        if self.closing {
            return;
        }
        if !self.busy.is_empty() {
            self.notify("Finish the current operation first");
            return;
        }
        if self.watching {
            self.busy = a.0;
            self.message = label(a.0).into();
            self.paused.push_back((a, then));
            return;
        }
        self.busy = a.0;
        self.message = if a.0 == "presets" && a.1["selected"].is_array() {
            "Backing up and applying settings…"
        } else {
            label(a.0)
        }
        .into();
        self.progress = None;
        if matches!(
            a.0,
            "subscribe" | "unsubscribe" | "download" | "repair" | "fast"
        ) {
            self.running = Some((a.0, strings(&a.1["ids"])));
            self.stopped = false;
            self.reindex()
        }
        self.work.push((a, then));
    }
    fn run(&mut self, a: Action) {
        self.start(a, cmd(""))
    }
    fn option(&mut self, k: &str, v: Value, then: Action) {
        let mut options = self.fields["options"].clone();
        options[k] = v;
        self.start(Action("settings", json!({"options":options,"key":k})), then)
    }
    fn review(&mut self, data: Value, launch: bool) {
        let mut p = Page::new("review", data);
        p.flags = json!({"launch":launch});
        p.review = Some(Box::new(crate::dialogs::review::Review::new(
            &self.board,
            &mut p.data,
        )));
        self.push(p)
    }
    pub fn finish(&mut self, a: Action, then: Action, result: Result<Reply, String>) {
        let Action(op, args) = a;
        if then.0 == "background" {
            match op {
                "watch" => {
                    self.watching = false;
                    self.last_watch = Some(Instant::now());
                    if let Ok(Reply::Library(v)) = result {
                        self.populate(v, op);
                        self.notify("Mod folders changed. Refreshed the library.")
                    }
                    if let Some((a, b)) = self.paused.pop_front() {
                        self.busy = "";
                        self.start(a, b)
                    }
                }
                "probe" => {
                    self.checking = false;
                    if self.waiting_probe {
                        self.waiting_probe = false;
                        self.finish(cmd("probe"), cmd("launchCheck"), result);
                        return;
                    }
                    match result {
                        Ok(Reply::Data(v)) => self.fields["pending"] = v,
                        _ => self.notify("Could not check Steam. Using the saved pack."),
                    }
                }
                "update" => {
                    if let Ok(Reply::Data(v)) = result {
                        self.upgrade = v
                    }
                }
                "activity" => {
                    if let Ok(Reply::Data(v)) = result {
                        self.logs = strings(&v)
                    }
                }
                "compare" => {
                    self.comparison = match result {
                        Ok(Reply::Data(v)) => v,
                        Err(e) => json!({"error":e}),
                        _ => Value::Null,
                    }
                }
                _ => (),
            }
            return;
        }
        self.busy = "";
        self.message.clear();
        self.progress = None;
        if self.running.take().is_some() {
            self.reindex()
        }
        if self.closing {
            return;
        }
        let data = match result {
            Err(e) => {
                if op == "probe" && then.0 == "launchCheck" {
                    self.ask(
                        "Steam collection check failed",
                        format!("{e}\nUse your saved list for this launch?"),
                        vec![("Use saved list", cmd("autoUpdate"))],
                    );
                    return;
                }
                if e.to_lowercase().contains("cancelled")
                    && matches!(op, "import" | "export" | "location")
                {
                    return;
                }
                if !self.ready && self.modal() != "migration" {
                    self.pages.clear();
                    self.push(Page::new("startup", json!(e)));
                    return;
                }
                if op == "home" && args["action"] == "commit" {
                    self.ask(
                        "Couldn’t save Homebrew packs",
                        e,
                        vec![
                            ("Retry", cmd("dismiss")),
                            ("Discard edits", Action("home", json!({"action":"discard"}))),
                        ],
                    );
                    return;
                }
                if matches!(
                    op,
                    "save"
                        | "play"
                        | "download"
                        | "fast"
                        | "subscribe"
                        | "repair"
                        | "unsubscribe"
                        | "remove"
                        | "duplicates"
                        | "resume"
                ) {
                    self.run(cmd("view"))
                }
                self.ask("Couldn’t complete this action", e, vec![]);
                return;
            }
            Ok(Reply::Data(v)) => v,
            Ok(Reply::Library(v)) => {
                self.populate(v, op);
                Value::Null
            }
            Ok(Reply::Home { applied, view }) => {
                self.populate(view, op);
                self.draft = Value::Null;
                self.pop();
                if then.0.is_empty()
                    && ["added", "removed"]
                        .iter()
                        .any(|k| !arr(&applied[k]).is_empty())
                {
                    self.push(Page::new("applied", applied))
                }
                Value::Null
            }
            Ok(Reply::Transfers { failed, view }) => {
                self.populate(view, op);
                if !failed.is_empty() {
                    self.push(Page::new("failed", json!(failed)));
                    return;
                }
                if self.stopped {
                    return;
                }
                self.notify("Workshop task finished");
                Value::Null
            }
        };
        match op {
            "boot" | "initialize" | "migrate" => {
                if data["firstUse"] == true {
                    self.run(cmd("initialize"));
                    return;
                }
                if data["migration"].is_array() {
                    let mut p = Page::new("migration", data["migration"].clone());
                    p.selected = strings(&p.data)
                        .into_iter()
                        .filter(|k| k != "moves")
                        .collect();
                    self.push(p);
                    return;
                }
                self.pages.clear();
                self.last_watch = Some(Instant::now());
                if self.opt("check_pack") && op == "boot" {
                    self.background("probe")
                }
                if self.opt("check_launcher") {
                    self.background("update")
                }
                if self.paths_missing() {
                    self.fire(cmd("paths"))
                } else if self.configs {
                    self.run(preset("list", ""))
                }
            }
            "settings" => {
                if data["options"].is_object() {
                    self.fields["options"] = data["options"].clone()
                }
                match txt(&args["key"]) {
                    "panel" => self.details = self.fields["options"]["panel"] == "open",
                    "configs_side" | "configs_open" => {
                        self.configs = self.opt("configs_side") && self.opt("configs_open");
                        if self.configs && then.0.is_empty() {
                            self.run(preset("list", ""))
                        }
                    }
                    "activity" => {
                        self.activity = self.opt("activity");
                        if self.activity {
                            self.background("activity")
                        }
                    }
                    _ => (),
                }
                self.reveal = true;
            }
            "change" => {
                if args["mode"] == "reset" {
                    self.clear()
                }
                self.reveal = true
            }
            "save" => self.notify("Load order verified and saved."),
            "play" => {
                if data["review"].is_object() {
                    self.review(data["review"].clone(), true)
                } else {
                    self.notify("Verified load order. Starting RimWorld…")
                }
            }
            "home" if args["action"] != "commit" => {
                self.draft = if data["home"].is_array() {
                    data
                } else {
                    Value::Null
                };
                if self.modal() == "settings" && args["action"] == "link" {
                    self.page_mut().input.clear()
                }
            }
            "probe" => {
                self.fields["pending"] = data;
                self.current = then.0.is_empty() && self.fields["pending"].is_null();
                if then.0.is_empty() {
                    if self.current {
                        self.notify("Progression is up to date")
                    } else {
                        self.fire(cmd("updatesPage"))
                    }
                }
            }
            "apply" => {
                if self.modal() == "updates" {
                    self.pop()
                }
                self.notify("Collection changes applied")
            }
            "saves" => {
                if self.modal() == "importMenu" {
                    self.pop()
                }
                self.push(Page::new("saves", data))
            }
            "export" => {
                if let Some(path) = data.as_str() {
                    self.notify(format!("Exported {path}"))
                }
            }
            "import" if data.is_object() => {
                if matches!(self.modal(), "saves" | "importMenu") {
                    self.pop()
                }
                let mut p = Page::new("import", data);
                p.flags = json!({"preserve":true,"subscribe":true});
                p.selected = arr(&p.data["changes"])
                    .iter()
                    .map(|c| txt(&c["id"]).into())
                    .collect();
                self.push(p)
            }
            "updates" => {
                if args["active"] == true {
                    if !arr(&data).is_empty() {
                        self.start(Action("download", json!({"ids":data})), then);
                        return;
                    }
                } else {
                    let mut p = Page::new("local", data);
                    p.selected = strings(&p.data).into_iter().collect();
                    self.push(p)
                }
            }
            "presets" => {
                if data["changes"].is_array() {
                    self.review(data, false)
                } else if data["applied"] == true {
                    if self.modal() == "review" {
                        self.pop()
                    }
                    self.notify("Choices applied.");
                    if then.0 != "finishPlay" {
                        self.run(preset("list", ""))
                    }
                } else {
                    self.packs = data;
                    self.comparison = Value::Null;
                    if self.modal() == "name" {
                        self.pop()
                    }
                    if !matches!(txt(&args["op"]), "list" | "folder") {
                        self.notify(match txt(&args["op"]) {
                            "backup" => "Backup saved.",
                            "restore" => "Backup restored.",
                            "switch" => "Preset activated.",
                            "delete" => "Preset deleted.",
                            "rename" => "Preset renamed.",
                            "duplicate" => "Preset duplicated.",
                            _ => "New preset saved and activated.",
                        })
                    }
                    if self.modal() == "configs" {
                        let active = if matches!(txt(&args["op"]), "rename" | "duplicate") {
                            args["label"].clone()
                        } else {
                            self.packs["active"].clone()
                        };
                        self.page_mut().data = active;
                        self.page_mut().scroll = 0;
                        if self
                            .board
                            .iter()
                            .any(|r| r.installed && r.meta.package == "ferny.modconfigs")
                        {
                            self.background("compare")
                        }
                    }
                }
            }
            "upgrade" => {
                self.upgrade = Value::Null;
                self.pop();
                self.notify(txt(&data))
            }
            _ => (),
        }
        if !then.0.is_empty() {
            self.fire(then)
        }
    }
    fn paths_missing(&self) -> bool {
        ["local", "config"]
            .iter()
            .any(|k| txt(&self.fields["paths"][k]).is_empty())
    }
    pub fn removable(&self, id: &str) -> bool {
        self.board.find(id).is_ok_and(|r| {
            r.mode != "pinned" && (r.alternate || r.installed && r.meta.source == "Workshop")
        })
    }
    pub fn move_selected(&mut self) {
        if let Some((s, i)) = self.position() {
            let r = self.row(s, i);
            if r.meta.source == "Game" || r.excluded {
                return;
            }
            if !r.installed {
                self.fire(transfer(
                    if r.broken { "repair" } else { "subscribe" },
                    &self.selected.iter().cloned().collect::<Vec<_>>(),
                ));
                return;
            }
            let ids = self
                .picked()
                .filter(|r| r.installed && !r.excluded)
                .map(|r| r.meta.id.clone())
                .collect::<Vec<_>>();
            if !ids.is_empty() {
                self.run(mode(if s == 1 { "inactive" } else { "active" }, &ids))
            }
        }
    }
    fn enqueue(&mut self, action: &str, ids: Vec<String>) {
        for (_, v) in &mut self.queue {
            v.retain(|id| !ids.contains(id))
        }
        self.queue.retain(|(_, v)| !v.is_empty());
        if action != "cancel" && !ids.is_empty() {
            if let Some((_, v)) = self.queue.iter_mut().find(|(op, _)| *op == action) {
                v.extend(ids)
            } else {
                self.queue.push_back((task(action), ids))
            }
        }
        self.reindex();
        if self.busy.is_empty() && action != "cancel" {
            self.fire(cmd("drain"))
        }
    }
    pub fn fire(&mut self, a: Action) {
        let Action(op, v) = a;
        if self.closing {
            return;
        }
        if !self.busy.is_empty()
            && !matches!(
                op,
                "jobs"
                    | "status"
                    | "stop"
                    | "dismiss"
                    | "select"
                    | "flag"
                    | "actions"
                    | "transfer"
                    | "enqueue"
                    | "answer"
                    | "cancelQueue"
                    | "reorder"
                    | "pop"
            )
        {
            return;
        }
        match op {
            "" => (),
            "pop" => self.pop(),
            "dismiss" => {
                if matches!(self.modal(), "migration" | "startup") {
                    return;
                }
                if self.modal() == "settings" && !self.draft.is_null() {
                    self.run(Action("home", json!({"action":"commit"})))
                } else if self.busy.is_empty()
                    || matches!(self.modal(), "jobs" | "actions" | "confirm")
                {
                    self.pop()
                }
            }
            "answer" => {
                let Some((_, action)) = self
                    .page()
                    .buttons
                    .get(v.as_u64().unwrap_or_default() as usize)
                    .cloned()
                else {
                    return;
                };
                let remember = self.page().flags["remember"] == true;
                self.pop();
                if remember && self.running.is_none() {
                    self.option("confirm_removal", json!(false), action)
                } else {
                    self.fire(action)
                }
            }
            "retry" => {
                self.pages.clear();
                self.run(cmd("boot"))
            }
            "skip" | "migrate" => {
                let selected = if op == "skip" {
                    json!([])
                } else {
                    json!(self.page().selected)
                };
                self.run(Action("migrate", json!({"selected":selected})))
            }
            "dropdown" => self.push(Page::new("dropdown", v)),
            "chooseValue" => {
                let field = self.page().data.clone();
                self.pop();
                match txt(&field["key"]) {
                    "link" => self.page_mut().flags["mode"] = v,
                    "mode" => self.run(Action(
                        "home",
                        json!({"action":"mode","mode":v,"id":field["id"]}),
                    )),
                    k => self.option(k, v, cmd("")),
                }
            }
            "reviewFile" | "reviewValue" | "reviewToggle" | "reviewChoose" | "reviewRisk" => {
                let p = self.page_mut();
                if let Some(review) = &mut p.review {
                    review.action(op, &v, &p.input);
                }
            }
            "settings" | "paths" => self.push(Page::new(
                "settings",
                json!(if op == "paths" {
                    "File locations"
                } else {
                    "General"
                }),
            )),
            "tab" => {
                let p = self.page_mut();
                p.data = v;
                p.scroll = 0;
                self.hover = crate::scene::Hit::None;
                self.cursor = None
            }
            "flag" => {
                let p = self.page_mut();
                let k = txt(&v);
                p.flags[k] = json!(p.flags[k] != true);
                p.scroll = 0
            }
            "select" => {
                let set = &mut self.page_mut().selected;
                let key = txt(&v).to_string();
                if !set.remove(&key) {
                    set.insert(key);
                }
            }
            "option" => self.option(txt(&v[0]), v[1].clone(), cmd("")),
            "toggle" => {
                self.configs_front = false;
                self.option("panel", v, cmd(""))
            }
            "link" => {
                let p = self.page();
                let m = txt(&p.flags["mode"]);
                self.run(Action("home",json!({"action":"link","id":p.input.trim(),"mode":if m.is_empty(){"add"}else{m}})))
            }
            "local" => {
                if self.modal() == "settings" {
                    if !self.draft.is_null() {
                        self.start(Action("home", json!({"action":"commit"})), cmd("local"));
                        return;
                    }
                    self.pop()
                }
                self.run(cmd("updates"))
            }
            "check" => {
                if !self.fields["pending"].is_null() {
                    self.fire(cmd("updatesPage"))
                } else if !self.checking {
                    self.run(cmd("probe"))
                }
            }
            "updatesPage" => self.push(Page::new("updates", self.fields["pending"].clone())),
            "applyAll" => {
                let d = &self.fields["pending"];
                let add: Vec<_> = arr(&d["added"])
                    .iter()
                    .map(|i| txt(&i["item_id"]))
                    .filter(|id| !self.board.find(id).is_ok_and(|r| r.installed))
                    .collect();
                let remove: Vec<_> = arr(&d["removed"])
                    .iter()
                    .map(|i| txt(&i["item_id"]))
                    .filter(|id| self.removable(id))
                    .collect();
                self.ask("Apply all collection changes?",format!("Subscribe to {} new items and unsubscribe from {} removed Workshop items. Pinned and local copies are kept.",add.len(),remove.len()),vec![("Apply all changes",Action("applyAdd",json!([add,remove])))])
            }
            "applyAdd" => {
                let next = Action("applyRemove", v[1].clone());
                if arr(&v[0]).is_empty() {
                    self.fire(next)
                } else {
                    self.start(Action("subscribe", json!({"ids":v[0]})), next)
                }
            }
            "applyRemove" => {
                if arr(&v).is_empty() {
                    self.run(cmd("apply"))
                } else {
                    self.start(Action("unsubscribe", json!({"ids":v})), cmd("apply"))
                }
            }
            "upgrade" => self.push(Page::new("upgrade", self.upgrade.clone())),
            "hideUpgrade" => self.upgrade = Value::Null,
            "installUpgrade" => self.run(cmd("upgrade")),
            "saves" => self.push(Page::new("importMenu", Value::Null)),
            "readSaves" => self.run(cmd("saves")),
            "applyImport" => self.import_selected(),
            "activity" => {
                self.push(Page::new("activity", Value::Null));
                self.background("activity")
            }
            "status" => {
                if !self.busy.is_empty() || !self.queue.is_empty() {
                    self.fire(cmd("jobs"))
                } else if !self.board.missing.is_empty() {
                    self.clear();
                    self.select(2, 0, false, false, false);
                    self.offset[2] = 0
                }
            }
            "save" => {
                if self.board.dirty && txt(&self.fields["error"]).is_empty() {
                    self.run(Action("save", json!({"token":self.board.token})))
                }
            }
            "play" => {
                if self.paths_missing() {
                    self.fire(cmd("paths"))
                } else {
                    self.start(cmd("refresh"), cmd("beforePlay"))
                }
            }
            "beforePlay" => {
                if !txt(&self.fields["error"]).is_empty() {
                    self.fire(cmd("paths"))
                } else if self.checking {
                    self.waiting_probe = true;
                    self.busy = "probe";
                    self.message = label("probe").into()
                } else if self.fields["pending"].is_null() {
                    self.start(cmd("probe"), cmd("launchCheck"))
                } else {
                    self.fire(cmd("launchCheck"))
                }
            }
            "launchCheck" => {
                if self.fields["pending"].is_null() {
                    self.fire(cmd("autoUpdate"))
                } else {
                    self.ask(
                        "Collection changes found",
                        delta(&self.fields["pending"]),
                        vec![
                            ("Apply and continue", cmd("applyLaunch")),
                            ("Review changes", cmd("updatesPage")),
                            ("Keep saved list", cmd("autoUpdate")),
                        ],
                    )
                }
            }
            "applyLaunch" => self.start(cmd("apply"), cmd("autoUpdate")),
            "autoUpdate" => {
                if self.opt("auto_update") {
                    self.start(
                        Action("updates", json!({"active":true})),
                        cmd("duplicatesCheck"),
                    )
                } else {
                    self.fire(cmd("duplicatesCheck"))
                }
            }
            "duplicatesCheck" => {
                if self.board.duplicates.is_empty() {
                    self.fire(cmd("finishPlay"))
                } else {
                    self.ask(
                        "Duplicate local copies",
                        format!(
                            "{}\nMove these unused folders to a backup?",
                            self.board
                                .duplicates
                                .iter()
                                .map(|p| p.display().to_string())
                                .collect::<Vec<_>>()
                                .join("\n")
                        ),
                        vec![
                            ("Move copies", cmd("clean")),
                            ("Keep both", cmd("finishPlay")),
                        ],
                    )
                }
            }
            "clean" => self.start(
                Action("duplicates", json!({"token":self.board.token})),
                cmd("finishPlay"),
            ),
            "finishPlay" => self.run(Action("play", json!({"token":self.board.token}))),
            "actions" | "filters" | "jobs" => self.push(Page::new(op, v)),
            "filter" => {
                self.filter[v[0].as_u64().unwrap() as usize] ^= v[1].as_u64().unwrap() as u16;
                self.reindex()
            }
            "change" => {
                if self.modal() == "actions" {
                    self.pop()
                }
                self.run(Action(op, v))
            }
            "open" => {
                if self.modal() == "actions" {
                    self.pop()
                }
                self.run(Action(op, v))
            }
            "removeLocal" => {
                self.pop();
                let ids: Vec<_> = self
                    .picked()
                    .filter(|r| r.installed && r.meta.source == "Local")
                    .map(|r| &r.meta.id)
                    .collect();
                let next = Action("remove", json!({"ids":ids,"token":self.board.token}));
                if self.opt("confirm_removal") {
                    self.ask(
                        &format!("Remove {} local copies?", ids.len()),
                        "They will be moved to .progression-backups in your Mods folder.",
                        vec![("Remove", next)],
                    )
                } else {
                    self.run(next)
                }
            }
            "subMissing" | "getMissing" => {
                let ids: Vec<_> = self.visible[2]
                    .iter()
                    .map(|&i| self.row(2, i).meta.id.clone())
                    .collect();
                self.fire(transfer(
                    if op == "subMissing" {
                        "subscribe"
                    } else {
                        "download"
                    },
                    &ids,
                ))
            }
            "downloadSelected" => {
                let ids = self.page().selected.iter().cloned().collect();
                self.pop();
                self.enqueue("download", ids)
            }
            "retryLocal" | "skipFailed" => {
                let ids = strings(&self.page().data);
                self.pop();
                if op == "retryLocal" {
                    self.enqueue("download", ids)
                } else {
                    self.start(mode("inactive", &ids), cmd("play"))
                }
            }
            "transfer" => {
                if self.modal() == "actions" {
                    self.pop()
                }
                let mut ids = strings(&v["ids"]);
                ids.retain(|id| valid_id(id));
                ids.sort();
                ids.dedup();
                if ids.is_empty() {
                    self.notify("Select Workshop items first");
                    return;
                }
                let action = txt(&v["op"]);
                let enqueue = |a: &str| Action("enqueue", json!({"op":a,"ids":ids}));
                if action == "subscribe" && self.opt("fast") {
                    self.ask("Choose a subscription method","Normal subscriptions keep Steam open. Fast subscriptions stage new items and ask before restarting Steam.",vec![("Subscribe normally",enqueue("subscribe")),("Fast (experimental)",enqueue("fast"))])
                } else if action == "unsubscribe" && self.opt("confirm_removal") {
                    self.ask(
                        &format!("Unsubscribe from {} mods?", ids.len()),
                        "Steam will remove its Workshop copies. Local copies are kept.",
                        vec![("Unsubscribe", enqueue(action))],
                    );
                    if self.running.is_none() {
                        self.page_mut().flags["remember"] = json!(false)
                    }
                } else {
                    self.enqueue(action, ids)
                }
            }
            "enqueue" => self.enqueue(txt(&v["op"]), strings(&v["ids"])),
            "cancelQueue" => {
                self.queue.remove(v.as_u64().unwrap() as usize);
                self.reindex()
            }
            "reorder" => {
                let i = v.as_u64().unwrap() as usize;
                if i > 0 && i < self.queue.len() {
                    self.queue.swap(i, i - 1)
                }
            }
            "drain" => {
                if let Some((op, ids)) = self.queue.pop_front() {
                    self.start(Action(op, json!({"ids":ids})), cmd("drain"))
                }
            }
            "stop" => {
                self.stopped = true;
                self.session.progress(true, None);
                self.message = "Stopping…".into()
            }
            "configs" if self.opt("configs_side") => {
                self.configs_front = true;
                let open = v != false;
                self.option(
                    "configs_open",
                    json!(open),
                    if open { preset("list", "") } else { cmd("") },
                )
            }
            "configs" | "manage" | "configName" => {
                self.push(Page::new(
                    "configs",
                    if v.is_string() {
                        v
                    } else {
                        self.packs["active"].clone()
                    },
                ));
                if op != "configName" {
                    self.run(preset("list", ""))
                } else if self
                    .board
                    .iter()
                    .any(|r| r.installed && r.meta.package == "ferny.modconfigs")
                {
                    self.background("compare");
                }
            }
            "choose" => self.page_mut().data = v,
            "configMenu" => {
                self.page_mut().data = v.clone();
                self.push(Page::new("configMenu", v))
            }
            "newConfig" | "name" => {
                let mut p = Page::new(
                    "name",
                    if op == "newConfig" {
                        json!({"op":"new","name":""})
                    } else {
                        v
                    },
                );
                p.input = match txt(&p.data["op"]) {
                    "duplicate" => format!("{} copy", txt(&p.data["name"])),
                    "rename" => txt(&p.data["name"]).into(),
                    _ => String::new(),
                };
                self.push(p)
            }
            "submitName" => {
                let p = self.page();
                let mut args = p.data.clone();
                args["label"] = json!(p.input.trim());
                self.run(Action("presets", args))
            }
            "confirmPreset" => {
                let verb = txt(&v["op"]);
                let name = txt(&v["name"]);
                self.ask(
                    &format!("Confirm {verb}"),
                    format!(
                        "{} {name}?\nThe launcher backs up affected configs first.",
                        match verb {
                            "restore" => "Replace the active preset with",
                            "delete" => "Delete",
                            _ => "Switch to",
                        }
                    ),
                    vec![("Continue", Action("presets", v))],
                )
            }
            "applyReview" | "custom" => {
                let label = if op == "custom" {
                    let name = self.page().input.trim().to_owned();
                    self.pop();
                    name
                } else {
                    String::new()
                };
                let p = self.page();
                let d = &p.data;
                let Some(review) = &p.review else { return };
                let ids = review.selected();
                if review.comparing && ids.is_empty() {
                    return;
                }
                if op != "custom" && review.fork(ids.len()) {
                    self.push(Page::new("custom", Value::Null));
                    return;
                }
                self.start(Action("presets",json!({"op":d["op"],"name":d["name"],"token":d["token"],"label":label,"selected":ids})),if p.flags["launch"]==true{cmd("finishPlay")}else{cmd("")})
            }
            _ => self.run(Action(op, v)),
        }
    }
    fn import_selected(&mut self) {
        let p = self.page();
        let sub = p.flags["subscribe"] == true;
        let mut changes = arr(&p.data["changes"])
            .iter()
            .filter(|c| {
                p.selected.contains(txt(&c["id"]))
                    && (p.flags["preserve"] != true || c["locked"] != true)
            })
            .cloned()
            .collect::<Vec<_>>();
        let mut ids = vec![];
        if sub {
            for item in arr(&p.data["absent"]) {
                let id = txt(&item["id"]);
                let row = self.board.find(id);
                if row.is_err() {
                    changes.push(json!({"id":id,"name":item["name"],"on":true}))
                }
                if row.map_or(true, |r| r.required)
                    || changes.iter().any(|c| c["id"] == id && c["on"] == true)
                {
                    ids.push(id.to_owned())
                }
            }
        }
        self.pop();
        self.clear();
        self.start(
            Action("change", json!({"mode":"import","changes":changes})),
            if ids.is_empty() {
                cmd("")
            } else {
                transfer("subscribe", &ids)
            },
        )
    }
}
