"""Isolated Steam, game, and v1 profiles for native UI tests."""

import json
import os

# Two looping frames to detect accidental conversion to a static thumbnail.
GIF = bytes.fromhex(
    "47494638396101000100800000000000ffffff"
    "21ff0b4e45545343415045322e300301000000"
    "21f904000a0000002c0000000001000100000202440100"
    "21f904000a0000002c00000000010001000002024c01003b"
)


def fixture(root):
    mods = root / "Game/Mods"
    workshop = root / "Workshop"
    config = root / "Config/ModsConfig.xml"
    config.parent.mkdir()
    (root / "appmanifest_294100.acf").write_text("fixture")
    (config.parent / "Mod_11_Test.xml").write_text("<Root><x>1</x></Root>")
    (root / "Saves").mkdir()
    (root / "Saves/Example.rws").write_text(
        "<savegame><meta><modIds><li>ludeon.rimworld</li><li>example.mod1</li></modIds></meta><game/></savegame>"
    )
    config.write_text(
        "<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>"
    )
    names = [
        "Harmony",
        "Vanilla Expanded Framework",
        "HugsLib",
        "Common Sense",
        "Camera+",
        "Dubs Mint Menus",
        "Replace Stuff",
        "RimHUD",
        "Allow Tool",
        "Pick Up And Haul",
        "Interaction Bubbles",
        "Wall Light",
        "Realistic Rooms",
        "Color Coded Mood Bar",
        "Map Preview",
        "Better Workbench Management",
    ]
    for i in range(48):
        for source in (
            [mods, workshop] if i == 0 else [mods if i % 3 == 0 else workshop]
        ):
            about = source / str(100 + i) / "About"
            about.mkdir(parents=True)
            name = (
                names[i % len(names)] + ["", " · Patch", " · Add-on"][i // len(names)]
            )
            order = "<loadBefore><li>ludeon.rimworld</li></loadBefore>" if not i else ""
            if i == 1:
                order = (
                    "<modDependencies><li><packageId>Example.Mod0</packageId></li></modDependencies>"
                    "<modDependenciesByVersion><v1.6><li><packageId>Test.Absent</packageId>"
                    "<displayName>Absent Mod</displayName></li></v1.6></modDependenciesByVersion>"
                )
            package = "ferny.modconfigs" if i == 3 else f"example.mod{i}"
            (about / "About.xml").write_text(
                f"<ModMetaData><name>{name}</name><packageId>{package}</packageId>{order}<description>Isolated desktop test fixture</description></ModMetaData>",
                encoding="utf8",
            )
    (mods / "100/About/Preview.png").write_bytes(GIF)
    (workshop / "100/About/Preview.gif").write_bytes(GIF)
    ferny = mods / "103"
    (ferny / "Defs").mkdir()
    (ferny / "Defs/Preset.xml").write_text(
        "<Defs><ModlistConfigurator.ModlistPresetDef><defName>Test</defName><version>1.2</version><presetLabel>Test</presetLabel></ModlistConfigurator.ModlistPresetDef></Defs>"
    )
    (ferny / "Settings").mkdir()
    for filename in ("Mod_11_Test.xml", "Mod_12_Second.xml"):
        (config.parent / filename).write_text(
            "<Root><scale>1</scale><limit>20</limit></Root>"
        )
        (ferny / "Settings" / filename).write_text(
            "<Root><scale>2</scale><limit>30</limit></Root>"
        )
    (root / "profile.json").write_text(
        json.dumps(
            dict(
                paths=dict(local=str(mods), workshop=str(workshop), config=str(config)),
                options=dict(check_pack=False, missing="subscribe"),
            )
        )
    )
    (root / "collections.json").write_text(
        json.dumps(
            dict(
                items=[
                    dict(item_id=str(100 + i), collection="Core")
                    for i in [*range(25), 566, 567]
                ]
            )
        )
    )
    (root / "steamcmd").mkdir()
    (root / "steamcmd/steamcmd.exe").write_bytes(b"fixture")
    return config


def classic_fixture(root, config):
    import hashlib
    import zipfile

    v1 = root / "v1"
    key = hashlib.sha256(
        os.path.normcase(str(config.parent.resolve())).encode()
    ).hexdigest()[:24]
    store = v1 / "config-presets" / key
    (store / "presets").mkdir(parents=True)

    def save(name, data):
        (v1 / name).write_text(json.dumps(data))

    save(
        "settings.json",
        dict(
            mods_config_path=str(config),
            auto_update_on_launch=True,
            details_side="left",
            check_pack_on_launch=False,
            steamcmd_workers=7,
        ),
    )
    save(
        "homebrew_packs.json",
        dict(
            packs=[
                dict(
                    collection_id="4000",
                    title="Custom",
                    enabled=True,
                    mode="add",
                    items=[dict(item_id="129", title="My mod")],
                )
            ]
        ),
    )
    save(
        "mod_sources.json",
        dict(packages={"Example.Mod0": "steam", "missing.package": "local"}),
    )
    save("disabled_mods.json", dict(item_ids=["102"]))
    save("always_enabled.json", dict(item_ids=["126"]))
    save("list_moves.json", dict(active=[], inactive=["101"]))
    for file, name in [
        (store / "current.zip", "My active preset"),
        (store / "presets/other.zip", "Second colony"),
    ]:
        with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(
                "profile.json",
                json.dumps(
                    dict(
                        name=name,
                        format=2,
                        marker="",
                        stamp=0,
                        played_id=["Example", "1.0"],
                        pending_id=[],
                    )
                ),
            )
            z.writestr("played/Mod_11_Test.xml", "<Root><scale>3</scale></Root>")
            if file.parent.name == "presets":
                z.writestr("files/Mod_11_Test.xml", "<Root><scale>7</scale></Root>")
