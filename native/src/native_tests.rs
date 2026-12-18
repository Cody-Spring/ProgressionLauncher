use crate::{
    commands::{mode, transfer},
    engine::{Reply, View},
    library::{Board, Row},
    scene::{Hit, Scene},
    state::*,
    Entry,
};
use serde_json::{json, Value};
use std::sync::Arc;
fn row(id: &str, name: &str) -> Row {
    Row {
        meta: Entry {
            id: id.into(),
            name: name.into(),
            package: format!("author.{id}"),
            source: "Local",
            ..Default::default()
        },
        collection: "Core".into(),
        installed: true,
        ..Row::default()
    }
}
fn setup() -> State {
    let mut l = State::default();
    let mut remote = row("2", "Second");
    remote.meta.source = "Workshop";
    remote.collection = "Extra".into();
    remote.issue.push("Requires pack".into());
    let mut missing = row("19", "Missing");
    missing.installed = false;
    missing.required = true;
    let board = Board {
        token: "saved".into(),
        active: vec![row("1", "First"), remote, row("3", "Third")],
        inactive: vec![row("6", "Inactive")],
        missing: vec![missing],
        dirty: true,
        ..Board::default()
    };
    l.populate(View{board:Arc::new(board),fields:json!({"options":{"confirm_removal":true,"panel":"auto"},"paths":{"local":"mods","config":"settings"},"home":[]})},"boot");
    l
}
fn finish(l: &mut State, result: Reply) {
    let (action, next) = l.work.remove(0);
    l.finish(action, next, Ok(result))
}
fn view(l: &State) -> Reply {
    Reply::Library(View {
        board: l.board.clone(),
        fields: l.fields.clone(),
    })
}
#[test]
fn search_filters_and_selection() {
    let mut l = setup();
    l.search("frsit".into());
    assert!(l.visible[1].is_empty());
    l.search("frist".into());
    assert!(l.fuzzy);
    assert_eq!(l.visible[1], vec![0]);
    l.search("second author.2".into());
    assert!(!l.fuzzy);
    assert_eq!(l.primary, "2");
    l.search("nothing".into());
    assert!(l.selected.is_empty());
    l.clear();
    l.filter[1] = 1;
    l.reindex();
    assert_eq!(l.visible[1], vec![1]);
    l.filter[1] |= 1 << 9;
    l.reindex();
    assert!(l.visible[1].is_empty());
    l.clear();
    l.select(1, 0, false, false, true);
    l.select(1, 2, false, true, true);
    assert_eq!(l.selected.len(), 3);
    assert!(l.details);
    l.select(1, 1, true, false, true);
    assert_eq!(l.selected.len(), 2);
    l.select(0, 0, true, false, true);
    assert_eq!(l.selected.len(), 1);
    l.move_selected();
    assert_eq!(l.work[0].0 .1, json!({"mode":"active","ids":["6"]}));
}
#[test]
fn scene_virtualizes_and_hides_covered_controls() {
    let mut l = setup();
    let mut board = (*l.board).clone();
    board.active = (1..=4000)
        .map(|i| row(&i.to_string(), "Some mod"))
        .collect();
    l.populate(
        View {
            board: Arc::new(board),
            fields: l.fields.clone(),
        },
        "refresh",
    );
    for w in [920, 1100, 1360, 1920] {
        let scene = Scene::draw(&mut l, w, 710);
        assert!(scene.nodes.len() < 420);
        let r = scene.layout.lists[1];
        assert_eq!(scene.hit(r.0 + 120, r.1 + 45), Hit::Item(1, 0));
        l.fire(cmd("settings"));
        let dlg = Scene::draw(&mut l, w, 710);
        assert!(!dlg
            .hits
            .iter()
            .any(|(_, h)| matches!(h, Hit::Item(..) | Hit::Cmd("play"))));
        assert_eq!(dlg.layout.input.2, 0);
        l.fire(cmd("dismiss"));
    }
}
#[test]
fn launch_waits_for_pack_choice_and_uses_verified_token() {
    let mut l = setup();
    l.fire(cmd("play"));
    assert_eq!(l.busy, "refresh");
    let v = view(&l);
    finish(&mut l, v);
    assert_eq!(l.busy, "probe");
    finish(&mut l, Reply::Data(json!({"added":[{}],"removed":[]})));
    assert_eq!(l.modal(), "confirm");
    assert!(l.work.is_empty());
    l.fire(Action("answer", json!(0)));
    assert_eq!(l.busy, "apply");
    let v = view(&l);
    finish(&mut l, v);
    assert_eq!(l.work[0].0 .1["token"], "saved");
    finish(
        &mut l,
        Reply::Data(
            json!({"review":{"op":"review","name":"Player","token":"signature","changes":[{"id":8,"useNew":true},{"id":12,"useNew":false}]}}),
        ),
    );
    assert!(l.work.is_empty());
    l.fire(cmd("applyReview"));
    assert_eq!(l.busy, "presets");
    let args = &l.work[0].0 .1;
    assert_eq!(args["selected"], json!([8]));
    assert_eq!(args["token"], "signature");
    finish(&mut l, Reply::Data(json!({"applied":true})));
    assert_eq!(l.busy, "play")
}
#[test]
fn cancelled_launch_never_dispatches_play() {
    let mut l = setup();
    l.fire(cmd("play"));
    let v = view(&l);
    finish(&mut l, v);
    let (a, b) = l.work.remove(0);
    l.finish(a, b, Err("offline".into()));
    l.fire(cmd("dismiss"));
    assert!(l.work.is_empty());
    assert!(l.busy.is_empty())
}
#[test]
fn pending_watch_cannot_clobber_a_newer_edit() {
    let mut l = setup();
    l.watching = true;
    l.background("watch");
    l.fire(mode("disabled", &["1".into()]));
    assert_eq!(l.work.len(), 1);
    finish(&mut l, Reply::Data(Value::Null));
    assert_eq!(l.busy, "change");
    assert_eq!(l.work[0].0 .1["mode"], "disabled");
}
#[test]
fn queue_is_exclusive_and_unsubscribe_is_confirmed() {
    let mut l = setup();
    l.fire(transfer("unsubscribe", &["2".into()]));
    assert!(l.work.is_empty());
    l.fire(cmd("dismiss"));
    l.fire(transfer("download", &["2".into()]));
    assert_eq!(l.busy, "download");
    l.fire(transfer("subscribe", &["3".into(), "4".into(), "4".into()]));
    l.fire(transfer("repair", &["4".into()]));
    assert_eq!(l.queue[0].1, ["3"]);
    assert_eq!(l.queue[1].1, ["4"]);
    l.fire(cmd("stop"));
    let v = view(&l);
    let Reply::Library(view) = v else {
        unreachable!()
    };
    finish(
        &mut l,
        Reply::Transfers {
            failed: vec![],
            view,
        },
    );
    assert!(l.work.is_empty());
    l.fire(cmd("drain"));
    assert_eq!(l.busy, "subscribe")
}
#[test]
fn homebrew_commits_on_dismiss_and_displays_diff() {
    let mut l = setup();
    l.fire(cmd("settings"));
    l.fire(Action("home", json!({"action":"toggle","id":"12"})));
    finish(&mut l, Reply::Data(json!({"home":[]})));
    assert_eq!(l.modal(), "settings");
    l.fire(cmd("dismiss"));
    assert_eq!(l.work[0].0 .1["action"], "commit");
    let Reply::Library(view) = view(&l) else {
        unreachable!()
    };
    finish(
        &mut l,
        Reply::Home {
            view,
            applied: json!({"added":[{}],"removed":[]}),
        },
    );
    assert_eq!(l.modal(), "applied")
}
#[test]
fn import_respects_overrides_and_subscribes_only_after_success() {
    let mut l = setup();
    l.run_import_test();
    let a = &l.work[0].0 .1;
    assert_eq!(
        a["changes"],
        json!([{"id":"2","on":false},{"id":"999","name":"new","on":true}])
    );
    let v = view(&l);
    finish(&mut l, v);
    assert_eq!(l.busy, "subscribe");
    assert_eq!(l.work[0].0 .1["ids"], json!(["999"]))
}
impl State {
    fn run_import_test(&mut self) {
        self.fire(Action("import", json!({"name":"file"})));
        finish(
            self,
            Reply::Data(
                json!({"changes":[{"id":"1","on":false,"locked":true},{"id":"2","on":false}],"absent":[{"id":"999","name":"new"}]}),
            ),
        );
        self.fire(cmd("applyImport"))
    }
}

#[test]
fn inspector_and_hover_follow_the_current_row() {
    use crate::scene::Kind;
    let mut l = setup();
    l.select(1, 1, false, false, true);
    for (side, index, expected) in [(0, 0, 0x1a2330), (1, 1, 0x35485f), (2, 0, 0x1a2330)] {
        let scene = Scene::draw(&mut l, 1360, 820);
        let (row, _) = *scene
            .hits
            .iter()
            .find(|(_, hit)| *hit == Hit::Item(side, index))
            .unwrap();
        l.pos = (row.0 + 100, row.1 + 4);
        let hovered = Scene::draw(&mut l, 1360, 820);
        assert!(hovered
            .nodes
            .iter()
            .any(|n| n.rect == row && matches!(n.kind,Kind::Box{fill,..} if fill==expected)));
        assert!(hovered
            .actions
            .iter()
            .any(|a| a.0 == "open" && a.1 == json!({"action":"workshop","id":"2"})));
        assert!(!hovered.actions.iter().any(|a| a.0 == "change"));
    }
    let mut board = (*l.board).clone();
    board.active[0].meta.id = "local-only".into();
    l.board = Arc::new(board);
    l.select(1, 0, false, false, true);
    let scene = Scene::draw(&mut l, 960, 580);
    assert!(scene
        .actions
        .iter()
        .any(|a| a.0 == "open" && a.1["action"] == "folder"));
}
#[test]
fn menus_fit_at_edges_and_block_the_underlying_controls() {
    use crate::scene::Rect;
    let mut l = setup();
    l.select(1, 0, false, false, true);
    for kind in ["actions", "importMenu"] {
        for (x, y) in [(0, 0), (959, 579), (950, 300)] {
            let mut page = Page::new(kind, Value::Null);
            page.trigger = Some(Rect(x, y, 0, 0));
            l.push(page);
            let scene = Scene::draw(&mut l, 960, 580);
            assert!(scene.choices.len() >= 2);
            for &(Rect(left, top, w, h), hit) in &scene.choices {
                assert!(left > 0 && top > 0 && left + w < 960 && top + h < 580);
                assert_eq!(scene.hit(left + 1, top + 1), hit);
            }
            assert_eq!(scene.hit(0, 0), Hit::Cmd("dismiss"));
            assert_eq!(scene.layout.input.2, 0);
            l.pop();
        }
    }
}
#[test]
fn settings_tabs_fit_and_distinguish_all_homebrew_modes() {
    use crate::icons::Icon;
    use crate::scene::{Art, Kind};
    let mut l = setup();
    l.fields["home"] = json!([
      {"id":"1","title":"More","mode":"add","enabled":true,"count":1},
      {"id":"2","title":"Fewer","mode":"remove","enabled":true,"count":2},
      {"id":"3","title":"Custom","mode":"replace","enabled":true,"count":1}
    ]);
    l.fields["options"]["configs_side"] = json!(true);
    l.fields["dlc"] = json!(["a", "b", "c", "d", "e"]);
    l.fire(cmd("settings"));
    for tab in ["General", "File locations", "Advanced", "Homebrew packs"] {
        l.fire(Action("tab", json!(tab)));
        let scene = Scene::draw(&mut l, 960, 580);
        for (rect, _) in &scene.choices {
            assert!(rect.0 >= 0 && rect.1 >= 0 && rect.0 + rect.2 <= 960 && rect.1 + rect.3 <= 580)
        }
        if tab == "Homebrew packs" {
            let mut colors = std::collections::HashSet::new();
            for icon in [Icon::Plus, Icon::Minus, Icon::Replace] {
                let color = scene
                    .nodes
                    .iter()
                    .find_map(|n| match n.kind {
                        Kind::Image(Art::Symbol(i, c)) if i == icon => Some(c),
                        _ => None,
                    })
                    .unwrap();
                assert!(colors.insert(color))
            }
        }
    }
}

fn open_review(state: &mut State, op: &str, name: &str, changes: Value) {
    state.fire(crate::commands::preset(op, name));
    finish(
        state,
        Reply::Data(
            json!({"op":op,"name":name,"version":"7.8","token":"test","known":true,"changes":changes}),
        ),
    );
}

#[test]
fn reconcile_displays_the_setting_inside_an_xml_block() {
    use crate::scene::Kind;
    let mut l = setup();
    open_review(
        &mut l,
        "reconcile",
        "Player",
        json!([{
            "id": 17, "file": "Mod_3520130671_NiceBillTabMod.xml",
            "key": "SettingsBlock / ModSettings",
            "mine": {"@Class":"NiceBillTab.Settings","RecipeListMode":{"#":"2"}},
            "new": {"@Class":"NiceBillTab.Settings","#":""}
        }]),
    );
    for query in ["RecipeListMode", "recipe list mode"] {
        l.search(query.into());
        let scene = Scene::draw(&mut l, 960, 580);
        for expected in ["Recipe List Mode", "2", "Not set"] {
            assert!(scene
                .nodes
                .iter()
                .any(|n| matches!(&n.kind, Kind::Text {label, ..} if label == expected)));
        }
        let detail = scene.layout.review_detail.1;
        assert!(detail.starts_with("Recipe List Mode"));
        assert!(!detail.contains("Class") && !detail.contains('#'));
    }
    l.fire(cmd("reviewToggle"));
    l.fire(cmd("applyReview"));
    assert_eq!(l.work[0].0 .1["selected"], json!([17]));
}

#[test]
fn review_keeps_nested_fields_together_and_preserves_list_order() {
    let mut l = setup();
    open_review(
        &mut l,
        "review",
        "Player",
        json!([{
            "id": 8, "file": "Mod_1_One.xml", "key": "SettingsBlock / ModSettings",
            "mine": {"Options":{"$list":[["li",{"#":"a"}],["li",{"#":"b"}]]},"ZoomLevel":{"#":"3"}},
            "new": {"#":""},
            "old": {"ZoomLevel":{"#":"1"}}
        }]),
    );
    l.search("zoom".into());
    let s = Scene::draw(&mut l, 1360, 820);
    let detail = s.layout.review_detail.1;
    assert!(detail.contains("Options › Item 1") && detail.contains("Options › Item 2"));
    assert!(detail.contains("Zoom Level\nPrevious     1"));
    assert!(!detail.contains("$list"));
    assert_eq!(s.actions.iter().filter(|a| a.0 == "reviewValue").count(), 1);
    l.fire(cmd("reviewToggle"));
    l.fire(cmd("applyReview"));
    assert_eq!(l.work[0].0 .1["selected"], json!([8]));
}

#[test]
fn reconcile_keeps_choices_across_files_and_search() {
    let mut l = setup();
    open_review(
        &mut l,
        "reconcile",
        "Player",
        json!([
            {"file":"Mod_2_Two.xml","key":"scale","mine":"a","new":"b","id":9},
            {"file":"Mod_1_One.xml","key":"SettingsBlock / ModSettings / zoom","mine":"1","new":"3","id":7},
            {"file":"Mod_1_One.xml","key":"height","mine":"2","new":"4","id":5}
        ]),
    );
    let s = Scene::draw(&mut l, 960, 580);
    assert!(s.layout.review_detail.1.starts_with("zoom"));
    assert!(!s
        .actions
        .iter()
        .any(|a| matches!(a.0, "reviewRisk" | "applyReview")));
    l.fire(cmd("applyReview"));
    assert!(l.work.is_empty());
    l.search(" SECOND ".into());
    let s = Scene::draw(&mut l, 1360, 820);
    assert!(s.layout.review_detail.1.starts_with("scale"));
    l.fire(cmd("reviewToggle"));
    l.search("zoom".into());
    l.fire(Action("reviewChoose", json!({"all":false,"useNew":true})));
    l.fire(cmd("reviewToggle"));
    l.search("nowhere".into());
    let s = Scene::draw(&mut l, 960, 580);
    assert!(s.layout.review_detail.1.is_empty());
    assert!(!s.actions.iter().any(|a| a.0 == "reviewToggle"));
    l.fire(cmd("applyReview"));
    assert_eq!(l.work[0].0 .1["selected"], json!([5, 9]));
    assert_eq!(l.work[0].0 .1["token"], "test");
}

#[test]
fn update_filters_risk_and_merge_restores_defaults() {
    let mut l = setup();
    open_review(
        &mut l,
        "review",
        "Player",
        json!([
            {"file":"Mod_1_One.xml","key":"height","id":8,"useNew":true},
            {"file":"Mod_2_Two.xml","key":"scale","id":4,"useNew":true},
            {"file":"Mod_2_Two.xml","key":"speed","id":2,"risk":"Conflict","old":"1","useNew":false}
        ]),
    );
    let s = Scene::draw(&mut l, 960, 580);
    assert!(s.layout.review_detail.1.starts_with("speed"));
    assert!(s.layout.review_detail.1.contains("Previous"));
    l.fire(cmd("reviewRisk"));
    let s = Scene::draw(&mut l, 960, 580);
    assert_eq!(s.actions.iter().filter(|a| a.0 == "reviewFile").count(), 1);
    assert_eq!(s.actions.iter().filter(|a| a.0 == "reviewValue").count(), 1);
    l.fire(Action("reviewChoose", json!({"all":true,"useNew":false})));
    l.fire(Action("reviewChoose", json!({"all":false,"useNew":null})));
    l.fire(cmd("applyReview"));
    assert_eq!(l.work[0].0 .1["selected"], json!([4]));
}

#[test]
fn partial_stock_reconciliation_requires_a_personal_name() {
    let mut l = setup();
    open_review(
        &mut l,
        "reconcile",
        STOCK,
        json!([{"file":"a","key":"a","id":1},{"file":"a","key":"b","id":2}]),
    );
    l.fire(cmd("reviewToggle"));
    l.fire(cmd("applyReview"));
    assert_eq!(l.modal(), "custom");
    l.fire(cmd("dismiss"));
    assert_eq!(l.modal(), "review");
    assert!(l.work.is_empty());
    l.fire(cmd("applyReview"));
    l.search("My mix".into());
    l.fire(cmd("custom"));
    assert_eq!(l.work[0].0 .1["label"], "My mix");
    assert_eq!(l.work[0].0 .1["selected"], json!([1]));
}

#[test]
fn config_manager_shows_red_mismatches_by_mod() {
    use crate::scene::Kind;
    let mut l = setup();
    l.push(Page::new("configs", json!("")));
    for (count, mods, want) in [
        (17, 10, "17 config mismatches in 10 mods"),
        (1, 1, "1 config mismatch in 1 mod"),
    ] {
        l.comparison = json!({"version":"7.8","count":count,"files":21,"mods":mods});
        let s = Scene::draw(&mut l, 960, 580);
        assert!(s
            .nodes
            .iter()
            .any(|n| matches!(&n.kind,Kind::Text{label,color:0xff7777,..} if label==want)));
    }
    assert_eq!(
        crate::presets::config_mod("Mod_123_One_More.xml"),
        ("123", "One_More")
    );
    assert_eq!(crate::presets::config_mod("Mod_123_Other.xml").0, "123");
    assert_eq!(crate::presets::config_mod("RimHUD/one.xml").0, "RimHUD");
}

#[test]
fn review_distinguishes_files_and_navigates_beyond_the_viewport() {
    let mut l = setup();
    let mut changes: Vec<_> = (0..50)
        .map(|n| json!({"file":"Mod_2_A.xml","id":n,"key":format!("Zoom {n}")}))
        .collect();
    changes.push(json!({"file":"Mod_2_B.xml","id":50,"key":"Speed"}));
    open_review(&mut l, "reconcile", "Player", json!(changes));
    let scene = Scene::draw(&mut l, 960, 580);
    let review = l.page_mut().review.as_mut().unwrap();
    assert!(review
        .accessible_label("reviewFile", &json!(0))
        .unwrap()
        .starts_with("Second · A"));
    assert!(review
        .accessible_label("reviewFile", &json!(1))
        .unwrap()
        .starts_with("Second · B"));
    for key in ["End", " ", "Right", " "] {
        assert!(review.navigate(key, &scene.layout.review_tables));
    }
    assert_eq!(review.selected(), vec![49, 50]);
    assert!(Scene::draw(&mut l, 960, 580)
        .layout
        .review_detail
        .1
        .starts_with("Speed"));
}
