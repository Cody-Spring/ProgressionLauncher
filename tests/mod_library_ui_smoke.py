"""Check list identity, selection and filtering using real withdrawn Tk widgets."""
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('launcher_ui_test')
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH', 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    local, workshop, config = root / 'Game/Mods', root / 'Workshop', root / 'Config/ModsConfig.xml'
    local.mkdir(parents=True)
    workshop.mkdir()
    config.parent.mkdir()
    config.write_text('<ModsConfigData><version>1.7</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    required = {}
    for number, name, dependency in ((10000001, 'Harmony', ''), (10000002, 'Vanilla Expanded Framework', 'test.mod10000001'), (10000003, 'Anomaly Retexture', 'ludeon.rimworld.anomaly'), (10000004, 'Extra Local Mod', '')):
        about = local / str(number) / 'About'
        about.mkdir(parents=True)
        (about / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>test.mod{number}</packageId><author>Tester</author><supportedVersions><li>1.5</li><li>1.6</li></supportedVersions><description>[b]Hello[/b] &lt;color=#ffcc00&gt;world&lt;/color&gt;</description><modDependencies><li><packageId>{dependency}</packageId></li></modDependencies></ModMetaData>')
        if number != 10000004: required[str(number)] = app.WorkshopItem('Core', str(number), name)
    required['9999999999'] = app.WorkshopItem('Content', '9999999999', 'Missing Workshop Mod')
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.save_configured_paths()
        with patch.object(app, 'save_settings') as save:
            ui.save_configured_paths()
            save.assert_not_called()
        def settle_input():
            settled = app.tk.BooleanVar(ui)
            ui.after(120, settled.set, True)
            ui.wait_variable(settled)
        # Steam still lists the ID but has stopped returning the Workshop title.
        hidden = '1234567890'
        hidden_workshop = root / 'HiddenWorkshop'
        about = hidden_workshop / hidden / 'About'
        about.mkdir(parents=True)
        (about / 'About.xml').write_text('<ModMetaData><name>Hidden Mod</name><packageId>test.hidden</packageId></ModMetaData>')
        snapshot = {hidden: app.WorkshopItem('Core', hidden, '', True)}
        hidden_result = app.scan_with_required(snapshot, hidden_workshop, local, config, lambda _: None)
        ui.current_result = hidden_result
        ui.render_result(hidden_result)
        assert ui.tree.item('active:' + hidden, 'values')[-1] == 'Hidden Mod'
        hidden_result.disabled_ids.add(hidden)
        ui.render_result(hidden_result)
        assert ui.inactive_tree.item('inactive:' + hidden, 'values') == ('Hidden Mod',)
        hidden_result.required[hidden] = app.WorkshopItem('Core', hidden, hidden)
        ui.render_result(hidden_result)
        assert ui.inactive_tree.item('inactive:' + hidden, 'values') == ('Hidden Mod',)

        result = app.scan_with_required(required, workshop, local, config, lambda _: None, excluded_dlcs={'ludeon.rimworld.anomaly'})
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        assert len(ui.tree.get_children()) == 3, 'Game plus two eligible mods'
        assert len(ui.inactive_tree.get_children()) == 2, 'Extra and DLC excluded'
        assert ui.missing_tree.get_children() == ('missing:9999999999',), 'Missing pack mods get their own list'
        assert ui.tree.item('active:10000001', 'category') == 'pack' and ui.tree.item('active:ludeon.rimworld' if ui.tree.exists('active:ludeon.rimworld') else ui.tree.get_children()[0], 'category') == 'game'
        assert ui.inactive_tree.item('inactive:10000004', 'category') == 'extra'
        assert ui.tree.item('active:10000001', 'status') == 'check', 'Pack mods get a green check'
        assert ui.inactive_tree.item('inactive:10000004', 'status') == 'caution', 'Mods outside the pack get a caution sign'
        assert ui.inactive_tree.item('inactive:10000003', 'status') == 'disabled'
        assert ui.missing_tree.item('missing:9999999999', 'status') == 'missing'
        assert ui.inactive_tree.item('inactive:10000004', 'values') == ('Extra Local Mod',), 'No Status or Pack column'
        assert ui.inactive_tree.item('inactive:10000004', 'source') == 'local' and not ui.inactive_tree.item('inactive:10000004', 'dual')
        iid = 'active:10000002'
        assert ui.main_layout() == [ui.mod_table_frame] and ui.details_panel.get() == 'auto', 'Mod details start collapsed'
        ui.tree.selection_set(iid)
        ui.mod_selection_changed(ui.tree)
        ui.update()
        assert ui.main_layout() == [ui.mod_table_frame], 'Selecting from code does not open details'
        assert ui.tree.bind('<<ModClicked>>'), 'Rows report clicks'
        ui.mod_row_clicked()
        ui.update()
        assert ui.main_layout() == [ui.mod_table_frame, ui.inspector], 'Clicking a mod opens details'
        assert ui.detail_title.get() == 'Vanilla Expanded Framework'
        details = ui.detail_text.get('1.0', 'end')
        assert ui.detail_pills[:2] == ('check', 'In Progression'), ui.detail_pills
        assert ui.detail_subtitle.get().startswith('by Tester · RimWorld 1.5, 1.6'), ui.detail_subtitle.get()
        assert 'REQUIRES' in details and 'Harmony' in details and 'test.mod10000002' in details, details
        assert 'Hello world' in details and '[b]' not in details, 'About.xml description without markup'
        harmony = next(tag for tag, command in ui.detail_links.items() if ui.detail_text.tag_ranges(tag) and 'Harmony' in ui.detail_text.get(*ui.detail_text.tag_ranges(tag)))
        ui.detail_links[harmony]()
        assert ui.selected_item_ids() == {'10000001'} and ui.detail_title.get() == 'Harmony', 'Dependency chips jump to the mod'
        ui.tree.selection_set(iid)
        ui.mod_selection_changed(ui.tree)
        assert str(ui.subscribe_button.cget('style')) == 'PanelAccent.TButton'
        assert not ui.reset_pack_button.winfo_manager(), 'Reset to Progression hides while nothing is moved'
        assert ui.selected_item_ids() == {'10000002'}
        assert ui.tree.item(iid, 'values')[1] == 'Vanilla Expanded Framework', 'Names must lead instead of Workshop IDs'
        before_ids = ui.tree.get_children()
        ui.apply_mod_filters()
        ui.update()
        assert ui.tree.get_children() == before_ids
        assert ui.selected_item_ids() == {'10000002'}, 'Refresh must retain selection'
        ui.mod_search.set('test.mod10000002')
        ui.apply_mod_filters()
        assert ui.tree.get_children() == (iid,), 'Search package IDs too'
        ui.clear_mod_search()
        ui.sort_inactive_mods('title')
        assert ui.mod_row_name(ui.row_records[ui.inactive_tree.get_children()[0]]) == 'Anomaly Retexture'
        ui.sort_inactive_mods('title')
        assert ui.mod_row_name(ui.row_records[ui.inactive_tree.get_children()[0]]) == 'Extra Local Mod'
        ui.inactive_tree.selection_set('inactive:10000004')
        ui.mod_selection_changed(ui.inactive_tree)
        ui.update()
        ui.always_enable_selected()
        ui.update()
        assert ui.selected_tree is ui.tree
        assert ui.selected_item_ids() == {'10000004'}, 'A pin moving to Active must stay selected'
        assert ui.detail_title.get() == 'Extra Local Mod'
        assert 'Pinned' in ui.tree.item('active:10000004', 'status_text')
        ui.disable_selected()
        ui.update()
        assert ui.selected_tree is ui.inactive_tree
        assert ui.selected_item_ids() == {'10000004'}, 'Disabled selection moves to Inactive'
        ui.reset_selected()
        ui.update()
        assert not app.load_always_enabled_ids() and not app.load_disabled_ids()
        assert len(app.load_action_history()) == 3
        assert app.latest_undoable_change() and not hasattr(ui, 'undo_button'), 'No Undo button, but undo is available'
        assert ui.bind('<Control-z>'), 'Ctrl+Z still undoes'
        ui.undo_shortcut()
        assert app.load_disabled_ids() == {'10000004'}, 'Undo reset restores Disabled'
        ui.undo_last_mod_change()
        assert app.load_always_enabled_ids() == {'10000004'}, 'Undo disable restores Pinned'
        ui.undo_last_mod_change()
        assert not app.load_always_enabled_ids() and not app.load_disabled_ids()
        assert app.latest_undoable_change() is None
        ui._busy = True
        real_after = ui.after
        def dialog_after(delay, callback, *args):
            if delay == 0:
                return callback(*args)
            return real_after(delay, callback, *args)
        pins_before = app.load_always_enabled_ids()
        with patch.object(ui, 'after', side_effect=dialog_after), patch.object(ui, 'wait_window', side_effect=lambda dialog: dialog.destroy()):
            assert not ui.review_unavailable_items(ui.current_result, ['9999999999'])
        assert app.load_always_enabled_ids() == pins_before and not app.load_disabled_ids()
        with patch.object(ui, 'after', side_effect=dialog_after), patch.object(ui, 'wait_window', side_effect=lambda dialog: dialog.accept()):
            assert ui.review_unavailable_items(ui.current_result, ['9999999999'])
        assert app.load_disabled_ids() == {'9999999999'}
        assert app.latest_undoable_change()['action'] == 'Skip unavailable mods'
        ui._busy = False
        ui.undo_last_mod_change()
        assert not app.load_disabled_ids(), 'Skipping an unavailable item is undoable'
        ui.change_mod_overrides({'10000001', '10000002'}, 'pinned', 'Enable / pin')
        assert len(app.latest_undoable_change()['mods']) == 2, 'Multi-selection is one undo action'
        app.save_always_enabled_ids({'10000001', '10000002', '77777777'})
        ui.undo_last_mod_change()
        assert app.load_always_enabled_ids() == {'77777777'}, 'Undo must preserve unrelated choices'
        app.save_always_enabled_ids(set())
        ui.change_mod_overrides({'10000001'}, 'pinned', 'Enable / pin')
        app.save_always_enabled_ids(set())
        ui.undo_last_mod_change()
        assert not app.load_always_enabled_ids(), 'Conflict must not overwrite current choices'
        app.save_always_enabled_ids({'10000001'})
        ui.undo_last_mod_change()
        assert not app.load_always_enabled_ids()
        history_size = len(app.load_action_history())
        ui.change_mod_overrides({'10000001'}, 'default', 'Use pack default')
        assert len(app.load_action_history()) == history_size, 'No-op must not consume an undo slot'
        prior_files = {path: path.read_bytes() for path in (app.ALWAYS_ENABLED_PATH, app.DISABLED_MODS_PATH, app.ACTION_HISTORY_PATH)}
        with patch.object(app, 'save_disabled_ids', side_effect=OSError('test save failure')):
            try: app.commit_mod_choices({'pinned': {'10000001'}, 'disabled': set(), 'active': {'10000004'}, 'inactive': set()}, {'kind': 'mods', 'id': 'failure', 'mods': []})
            except OSError: pass
            else: raise AssertionError('Expected save failure')
        assert all(path.read_bytes() == data for path, data in prior_files.items()), 'Failed save must roll back overrides and history'
        assert app.load_list_moves() == (set(), set()), 'and list moves'
        ui.update()
        log = app.ACTIVITY_LOG_PATH.read_text(encoding='utf-8')
        assert 'Extra Local Mod (10000004)' in log and 'Pinned → Disabled' in log and 'Undo:' in log
        snapshot = dict(required)
        snapshot['3628433732'] = app.WorkshopItem('Core', '3628433732', 'Mighty-Liver Tweak')
        ui.current_result = app.scan_with_required(snapshot, workshop, local, config, lambda _: None)
        ui.render_result(ui.current_result)
        assert ui.missing_tree.exists('missing:3628433732')
        assert not any(iid.endswith(':3667792009') for tree in ui.list_trees for iid in tree.get_children())
        ui.missing_tree.selection_set('missing:3628433732')
        ui.mod_selection_changed(ui.missing_tree)
        assert ui.selected_workshop_item_ids() == ['3628433732']
        ui.tree.selection_set('active:10000001')
        ui.mod_selection_changed(ui.tree)
        ui.always_enable_selected()
        assert app.load_always_enabled_ids() == {'10000001'}
        ui.reset_selected()
        assert not app.load_always_enabled_ids()
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        class Click:
            def __init__(self, tree, iid): self.y = tree.get_children().index(iid) * app.ModListView.ROW_HEIGHT + 5 - tree._top
        history = len(app.load_action_history())
        def no_choices():
            return not app.load_always_enabled_ids() and not app.load_disabled_ids() and app.load_list_moves() == (set(), set())
        ui.toggle_row_activity(ui.inactive_tree, Click(ui.inactive_tree, 'inactive:10000004'))
        assert app.load_list_moves() == ({'10000004'}, set()) and not app.load_always_enabled_ids(), 'Double-click moves an extra mod to Active without pinning it'
        assert 'active:10000004' in ui.tree.get_children() and ui.tree.item('active:10000004', 'status_text') == 'Not in Progression · Moved to Active'
        ui.toggle_row_activity(ui.tree, Click(ui.tree, 'active:10000004'))
        assert no_choices() and 'inactive:10000004' in ui.inactive_tree.get_children(), 'Double-click deactivates it again'
        ui.toggle_row_activity(ui.tree, Click(ui.tree, 'active:10000002'))
        assert app.load_list_moves() == (set(), {'10000002'}) and not app.load_disabled_ids(), 'Make inactive is not Disable'
        assert 'inactive:10000002' in ui.inactive_tree.get_children()
        assert ui.inactive_tree.item('inactive:10000002', 'status') == 'check' and ui.inactive_tree.item('inactive:10000002', 'status_text') == 'In Progression · Moved to Inactive'
        ui.toggle_row_activity(ui.inactive_tree, Click(ui.inactive_tree, 'inactive:10000002'))
        assert no_choices() and 'active:10000002' in ui.tree.get_children(), 'Double-click restores a pack mod'
        ui.toggle_row_activity(ui.inactive_tree, Click(ui.inactive_tree, 'inactive:10000003'))
        assert no_choices(), 'DLC-excluded mods stay excluded'
        assert len(app.load_action_history()) == history + 4
        ui.inactive_tree.selection_set('inactive:10000004')
        ui.toggle_selected_activity(ui.inactive_tree)
        assert app.load_list_moves()[0] == {'10000004'}, 'Enter/Space activates the selection'
        ui.tree.selection_set('active:10000004')
        ui.drop_rows(ui.tree, ui.inactive_tree)
        assert no_choices(), 'Dragging onto Inactive deactivates'
        ui.drop_rows(ui.tree, ui.missing_tree)
        assert no_choices(), 'Missing is not a drop target'
        # Mixed selection: one history entry, so one Ctrl+Z puts both back.
        ui.tree.selection_set('active:10000001', 'active:10000002')
        ui.toggle_selected_activity(ui.tree)
        assert app.load_list_moves() == (set(), {'10000001', '10000002'}) and len(app.latest_undoable_change()['mods']) == 2
        assert str(ui.reset_pack_button['state']) == 'normal', 'Reset to Progression is offered once mods were moved'
        assert ui.reset_pack_button.winfo_manager() == 'pack', 'and shown'
        # Right-click choices.
        def menu_labels(tree, *iids):
            tree.selection_set(*iids); ui.mod_selection_changed(tree)
            return [label for group in ui.mod_context_actions(tree) for label, _ in group]
        labels = menu_labels(ui.inactive_tree, 'inactive:10000002')
        assert 'Disable' in labels and 'Enable' not in labels and 'Reset to Progression default' in labels and 'Pin to always include' not in labels, labels
        ui.disable_selected()
        assert app.load_disabled_ids() == {'10000002'} and app.load_list_moves() == (set(), {'10000001'}), 'Disable replaces the move'
        assert ui.inactive_tree.item('inactive:10000002', 'status') == 'disabled'
        assert ui.inactive_tree.item('inactive:10000002', 'status_text') == 'Included, but disabled'
        labels = menu_labels(ui.inactive_tree, 'inactive:10000002')
        assert 'Enable' in labels and 'Disable' not in labels, labels
        labels = menu_labels(ui.inactive_tree, 'inactive:10000004')
        assert 'Pin to always include' in labels and 'Disable' not in labels and 'Unpin' not in labels, labels
        ui.pin_selected()
        assert app.load_always_enabled_ids() == {'10000004'} and 'active:10000004' in ui.tree.get_children()
        assert ui.tree.item('active:10000004', 'status_text') == 'Not in Progression · Pinned to always include'
        assert 'Unpin' in menu_labels(ui.tree, 'active:10000004')
        ui.reset_pack_button.invoke()
        assert app.load_list_moves() == (set(), set()), 'Reset to Progression clears list moves'
        assert app.load_always_enabled_ids() == {'10000004'} and app.load_disabled_ids() == {'10000002'}, 'and keeps pins and disables'
        assert 'active:10000001' in ui.tree.get_children() and 'active:10000004' in ui.tree.get_children() and 'inactive:10000002' in ui.inactive_tree.get_children()
        assert str(ui.reset_pack_button['state']) == 'disabled' and not ui.reset_pack_button.winfo_manager(), 'Nothing left to reset'
        assert app.latest_undoable_change()['action'] == 'Reset to Progression'
        ui.undo_last_mod_change()
        assert app.load_list_moves() == (set(), {'10000001'}), 'Ctrl+Z brings the moves back'
        ui.reset_to_progression()
        menu_labels(ui.tree, 'active:10000004'); ui.unpin_selected()
        menu_labels(ui.inactive_tree, 'inactive:10000002'); ui.enable_selected()
        assert no_choices() and 'active:10000002' in ui.tree.get_children() and 'inactive:10000004' in ui.inactive_tree.get_children()
        # PLAY NOW colour follows the status line.
        ui.update_play_status()
        assert ui.play_status.kind == 'download' and ui.play_button.tone == 'yellow', 'Missing mods make PLAY NOW yellow'
        with patch.object(app, 'pack_status', return_value=app.PackStatus('ready', 'Progression pack fully installed!', [])):
            ui.update_play_status(); assert ui.play_button.tone == 'green'
        with patch.object(app, 'pack_status', return_value=app.PackStatus('extras', 'plus extras', [])):
            ui.update_play_status(); assert ui.play_button.tone == 'blue'
        ui.update_play_status()
        shown = {kind: [symbol for symbol, chip in chips.items() if chip.winfo_manager()] for kind, chips in ui.list_chips.items()}
        assert shown == {'active': ['check', 'local'], 'inactive': ['caution', 'disabled', 'local'], 'missing': []}, shown
        assert not ui.show_game_filter.get()
        ui.game_filter_checkbox.invoke()
        assert app.load_settings()['show_game_filter'] and ui.list_chips['active']['game'].winfo_manager()
        assert ui.list_chips['inactive']['caution'].count == 1
        active_before = ui.tree.get_children()
        ui.toggle_symbol_filter('caution', 'inactive')
        assert ui.inactive_tree.get_children() == ('inactive:10000004',), 'Chips filter their own list'
        assert ui.tree.get_children() == active_before and ui.missing_tree.get_children() == ('missing:9999999999',), 'and leave the other lists alone'
        assert ui.clear_filters_button.winfo_manager() == 'grid'
        ui.toggle_symbol_filter('disabled', 'inactive')
        assert len(ui.inactive_tree.get_children()) == 2, 'Chips combine'
        ui.toggle_symbol_filter('game', 'active')
        assert len(ui.tree.get_children()) == 1 and len(ui.inactive_tree.get_children()) == 2
        ui.game_filter_checkbox.invoke()
        assert not app.load_settings()['show_game_filter'] and not ui.list_chips['active']['game'].winfo_manager()
        assert ui.tree.get_children() == active_before and ui.list_filters['inactive'] == {'caution', 'disabled'}
        ui.toggle_symbol_filter('caution', 'inactive'); ui.toggle_symbol_filter('disabled', 'inactive')
        assert len(ui.inactive_tree.get_children()) == 2 and ui.tree.get_children() == active_before, 'No chips shows everything'
        assert not any(ui.list_filters.values())
        assert str(ui.missing_download_button['state']) == 'normal', 'Missing header offers a download'
        assert ui.missing_download_button.cget('text') == 'Download Local Copy'
        assert str(ui.missing_subscribe_button['state']) == 'normal', 'Missing header offers a Steam subscription'
        assert ui.missing_panel.winfo_manager() == 'grid', 'Missing Mods shows while something is missing'
        with patch.object(ui, 'run_steam_subscription') as subscribe:
            ui.missing_subscribe_button.invoke()
            subscribe.assert_called_once_with('subscribe', ['9999999999'])
        def answer(choice, dont_ask):
            def fake_wait(dialog):
                buttons = {}
                def walk(widget):
                    for child in widget.winfo_children():
                        if isinstance(child, app.ttk.Button):
                            buttons[child.cget('text')] = child
                        walk(child)
                walk(dialog)
                assert {'Subscribe on Steam', 'Download Local Copy', 'Launch anyway', 'Cancel'} <= set(buttons), buttons
                dialog.dont_ask.set(dont_ask)
                buttons[choice].invoke()
            return fake_wait
        with patch.object(ui, 'wait_window', side_effect=answer('Cancel', True)):
            assert ui.prompt_missing_mods(['9999999999']) is None and ui.missing_mods_action.get() == 'ask', 'Cancel never saves a choice'
        with patch.object(ui, 'wait_window', side_effect=answer('Launch anyway', False)):
            assert ui.prompt_missing_mods(['9999999999']) == 'ignore' and ui.missing_mods_action.get() == 'ask'
        with patch.object(ui, 'wait_window', side_effect=answer('Download Local Copy', True)):
            assert ui.prompt_missing_mods(['9999999999']) == 'download'
        assert ui.missing_mods_action.get() == 'download' and app.load_settings()['missing_mods_action'] == 'download', "Don't ask again is remembered"
        ui.missing_mods_action.set('ask'); ui.save_configured_paths()
        assert ui.pending_label.cget('text'), 'The badge shows the list is not applied yet'
        app.write_mods_config(ui.current_result, lambda _: None, ui.current_sort_result)
        ui.update_pending_badge()
        assert not ui.pending_label.cget('text'), 'Badge clears once ModsConfig matches'
        assert ui.main_layout() == [ui.mod_table_frame, ui.inspector] and ui.details_handle.bind('<Button-1>')
        ui.toggle_details()
        assert ui.main_layout() == [ui.mod_table_frame] and ui.details_handle.winfo_manager() == 'grid', 'Clicking the handle hides details'
        assert app.load_settings()['details_panel'] == 'closed'
        ui.mod_row_clicked()
        assert ui.main_layout() == [ui.mod_table_frame], 'Once you close details, clicking a mod leaves them closed'
        ui.toggle_details()
        assert ui.main_layout() == [ui.mod_table_frame, ui.inspector], 'Details panel collapses and returns'
        assert app.load_settings()['details_panel'] == 'open'
        ui.mod_search.set('harmony')
        assert ui.search_clear.winfo_manager() == 'place', 'An x appears in the search field'
        ui.clear_mod_search()
        assert not ui.search_clear.winfo_manager()
        image = app.tk.PhotoImage(master=ui, width=600, height=300)
        image.put('#336699', to=(0, 0, 600, 300))
        image.write(str(local / '10000002' / 'About' / 'Preview.png'), format='png')
        # Collect Tk garbage here: a Tk variable freed on the preview thread stalls it ~1 s outside mainloop.
        import gc; gc.collect()
        ui.tree.selection_set('active:10000002')
        ui.mod_selection_changed(ui.tree)
        deadline = time.monotonic() + 3
        while not ui.detail_preview.winfo_manager() and time.monotonic() < deadline:
            ui.update()
            time.sleep(.005)
        assert ui.detail_preview.winfo_manager() == 'grid' and ui.detail_preview.image.width() <= 250, 'Details show the scaled preview'
        ui.tree.selection_set('active:10000001')
        ui.mod_selection_changed(ui.tree)
        assert not ui.detail_preview.winfo_manager(), 'No preview, no image'
        deadline = time.monotonic() + 3
        while not ui.detail_placeholder.winfo_manager() and time.monotonic() < deadline:
            ui.update()
            time.sleep(.005)
        assert ui.detail_placeholder.winfo_manager() == 'grid', 'Mods without a preview get a placeholder'
        assert ui.main_layout()[-1] is ui.inspector, 'Details panel sits on the right'
        assert not hasattr(ui, 'selection_buttons') and not hasattr(ui, 'quick_frozen_button'), 'Selected mods and frozen profiles are gone'
        ui.mod_search.set('nothingmatchesxyz')
        ui.apply_mod_filters()
        assert not ui.tree.get_children() and not ui.inactive_tree.get_children() and not ui.missing_tree.get_children()
        assert ui.missing_tree.empty_text == 'No matching mods'
        assert ui.clear_filters_button.winfo_manager() == 'grid'
        assert not ui.selected_item_ids(), 'Search must not choose a different mod automatically'
        ui.clear_mod_search()
        ui.toggle_symbol_filter('missing', 'missing')
        ui.mod_search.set('workshpo')
        settle_input()
        assert ui.missing_tree.get_children() == ('missing:9999999999',)
        ui.clear_filters_button.invoke()
        assert not ui.mod_search.get() and not any(ui.list_filters.values())
        assert len(ui.tree.get_children()) == 3 and not ui.clear_filters_button.winfo_manager()
        panes = ui.main_layout()
        # Windows maps a transient dialog only when its owner is visible.
        ui.deiconify()
        ui.update()
        ui.show_settings(ui.advanced_frame)
        ui.update()
        assert ui.settings_window.state() == 'normal' and ui.settings_tabs.select() == str(ui.advanced_frame)
        ui.hide_settings()
        assert ui.settings_window.state() == 'withdrawn'
        assert ui.main_layout() == panes, 'Mod library stays available when settings are closed'
        settings = ui.show_settings()
        settings.update()
        assert settings.version_label.cget('text') == f'Progression Launcher v{app.APP_VERSION}'
        bottom = settings.version_label.master
        assert int(bottom.grid_info()['row']) == max(int(w.grid_info()['row']) for w in bottom.master.grid_slaves()), 'Version sits at the bottom of Settings'
        ui.hide_settings()
        ui.show_activity()
        ui.show_activity()
        assert ui.log_visible and ui.log_frame.winfo_manager() == "grid"
        ui.toggle_activity()
        assert not ui.log_visible
        update = app.LauncherUpdate("99.0.0", "v99.0.0", "ProgressionLauncher-v99.0.0.exe", True)
        ui.show_launcher_update(update)
        assert ui.update_banner.winfo_manager() == "grid"
        assert ui.update_button.cget("text") == "Download update"
        with patch.object(app.webbrowser, "open") as open_download:
            ui.choose_launcher_update()
            open_download.assert_called_once_with(update.download_url)
            ui.set_busy("Test download")
            ui.choose_launcher_update()
            assert open_download.call_count == 1
            assert ui.update_button.instate(["disabled"])
            ui.clear_busy()
            assert ui.update_button.instate(["!disabled"])
        ui.update_banner.grid_remove()
        ui.geometry('1280x680')
        ui.deiconify()
        ui.update()
        assert ui.winfo_reqwidth() <= 1280, 'Default layout must fit the minimum window width'
        ui.set_pack_button_state('found')
        ui.update()
        assert ui.winfo_reqwidth() <= 1280, 'The updates-found button must fit the minimum window width'
        ui.set_pack_button_state('idle')
        assert ui.tree.winfo_height() > 200 and ui.inactive_tree.winfo_height() > 180, 'Inactive keeps most of the shared column at the minimum size'
        assert ui.missing_tree.winfo_height() < 120, 'Missing Mods shrinks to its single row'
        assert ui.tree.winfo_rootx() > ui.inactive_tree.winfo_rootx() and ui.tree.winfo_rootx() > ui.missing_tree.winfo_rootx(), 'Active Mods is on the right'
        ui.geometry('960x580')
        ui.update()
        assert ui.play_button.winfo_rootx() + ui.play_button.winfo_width() <= ui.winfo_rootx() + ui.winfo_width()
        assert ui.search_entry.winfo_width() >= 100
        assert all(tree.winfo_width() >= 180 for tree in ui.list_trees)
        ui.set_pack_button_state('found')
        ui.update(); ui.update()
        assert not hasattr(ui, 'version_label') and ui.title() == 'Progression Launcher', 'No version in the header or title bar'
        for widget in (ui.pack_update_button, ui.settings_button, ui.refresh_button, ui.save_button,
                       ui.import_list_button, ui.export_list_button, ui.play_button):
            assert widget.winfo_rootx() >= ui.winfo_rootx() and widget.winfo_rootx() + widget.winfo_width() <= ui.winfo_rootx() + ui.winfo_width(), widget
        assert ui.pack_update_button.winfo_width() >= ui.pack_update_button.winfo_reqwidth() - 2, 'Updates-found text is not clipped'
        assert int(ui.play_button.cget('width')) >= ui.PLAY_MIN_WIDTH
        ui.pack_update_button.configure(padding="")
        ui.set_pack_button_state('idle')
        ui.geometry('1100x580')
        ui.update(); ui.update()
        assert int(ui.play_button.cget('width')) == ui.PLAY_WIDTH, 'PLAY NOW is full width again'
        ui.geometry('960x580'); ui.update()
        ui.tree.focus_set()
        ui.tree.body.event_generate('<End>')
        assert ui.tree.selection() == (ui.tree.get_children()[-1],)
        ui.tree.body.event_generate('<Home>')
        assert ui.tree.selection() == (ui.tree.get_children()[0],)
        ui.withdraw()
        ui.set_busy('Checking mods')
        assert not ui.refresh_button.enabled
        assert all(b.instate(['disabled']) for b in (ui.save_button, ui.import_list_button, ui.export_list_button))
        ui.clear_busy()
        assert ui.refresh_button.enabled
        ui.update()
        assert not errors, errors
        ui.change_mod_overrides({'10000004'}, 'pinned', 'Enable / pin')
        ui.update()
        ui.destroy()
        restarted = app.ProgressorApp()
        restarted.withdraw()
        assert app.latest_undoable_change(), 'Undo survives restart'
        assert 'Extra Local Mod (10000004)' in restarted.status.get('1.0', 'end'), 'Activity survives restart'
        restarted.undo_last_mod_change()
        assert not app.load_always_enabled_ids()
        restarted.destroy()
print('Active/Inactive/Missing lists, status symbols, double-click toggling, stable identities, selection moves, name/package search, attention/DLC filters, pins/defaults, settings, log and busy controls passed')
