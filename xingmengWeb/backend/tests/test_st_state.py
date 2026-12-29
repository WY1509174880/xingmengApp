import json
from types import SimpleNamespace

from app.modules.stories.st_state import initial, update, update_tables


def test_mvu_init_operations_and_snapshot_independence():
    state = initial([SimpleNamespace(title="[InitVar]", content="主角:\n  体力: 5\n  道具: []")])
    update(
        state,
        """<UpdateVariable>
    _.set('主角.体力', 5, 4); // modify
    _.add("主角.体力", 1);
    _.insert("主角.道具", {"名": "指南针", "有效": true});
    _.set('日志', '位置(西岸)');
    </UpdateVariable>""",
    )
    assert state == {"主角": {"体力": 5, "道具": [{"名": "指南针", "有效": True}]}, "日志": "位置(西岸)"}
    old = json.dumps(state)
    update(
        state,
        """<UpdateVariable><JSONPatch>[
        {"op":"delta","path":"/主角/体力","value":-2},
        {"op":"add","path":"/主角/道具/-","value":"地图"},
        {"op":"replace","path":"/主角/道具/0/有效","value":false},
        {"op":"remove","path":"/日志"}
    ]</JSONPatch></UpdateVariable>""",
    )
    assert state == {"主角": {"体力": 3, "道具": [{"名": "指南针", "有效": False}, "地图"]}}
    assert json.loads(old)["主角"]["体力"] == 5


def test_malformed_and_narrative_text_do_not_execute():
    state = {}
    update(
        state,
        """_.set('bad', 1)
        <UpdateVariable>_.set("bad", f()); _.set("ok", 3); _.set("__proto__.test", true);</UpdateVariable>""",
    )
    assert state == {"ok": 3}
    assert not initial([SimpleNamespace(title="[InitVar]", content="x: &a [*a]")])


def test_table_edits_replay():
    tables = {}
    update_tables(
        tables,
        """<tableEdit>
        insertRow(1, {0:'船长', 1:12})
        insertRow(1, {0:'领航员', 1:5})
        updateRow(1, 1, {1: 6})
        deleteRow(1, 0)
        </tableEdit>""",
    )
    assert tables["1"] == [{"0": "领航员", "1": 6}]


def test_helper_map_pairs_keep_folders_and_exclude_variables():
    from app.modules.cards.st_parser import helper_scripts
    extension = [["scripts", [{"content": "init()"}, {"enabled": False, "children": [{"content": "off()"}]}]],
                 ["variables", [{"content": "never()"}]]]
    scripts = helper_scripts({"extensions": {"tavern_helper": extension}})
    assert [(item["content"], item["enabled"]) for item in scripts] == [("init()", True), ("off()", False)]


def test_tavern_helper_script_formats():
    from app.modules.cards.st_parser import helper_scripts

    source = {
        "extensions": {
            "tavern_helper": {
                "scripts": [
                    {"name": "form", "content": "mount()"},
                    {"enabled": False, "scripts": [{"name": "off", "content": "disabled()"}]},
                ]
            },
            "TavernHelper_scripts": [
                {"type": "script", "value": {"name": "old", "content": "legacy()"}},
                {"value": {"content": "mount()"}},
            ],
        }
    }
    result = helper_scripts(source)
    assert [(r["name"], r["enabled"]) for r in result] == [("form", True), ("off", False), ("old", True)]

def test_regex_depth_bounds_survive_import_without_rewriting_source():
    from app.modules.cards.st_parser import parse_st_card_payload

    card = parse_st_card_payload({"data":{"name":"depth","extensions":{"regex_scripts":[
        {"findRegex":"^x", "replaceString":"<script>let a=b||0</script>", "minDepth":0, "maxDepth":"3"},
        {"findRegex":"^y", "minDepth":-1, "maxDepth":None},
    ]}}})
    first, other = card.regex_mods
    assert (first.min_depth, first.max_depth) == (0, 3)
    assert first.replace_string == "<script>let a=b||0</script>"
    assert other.min_depth is None and other.max_depth is None


def test_state_replays_mixed_declarations_in_source_order():
    from app.modules.stories.st_state import update
    state = update({}, """<UpdateVariable><initvar>
    world:
      bag: []
      coins: 3
    </initvar></UpdateVariable>
    <update><json_patch>[{"op":"insert","path":"/world/bag/-","value":"key"},
      {"op":"delta","path":"/world/coins","value":-1}]</json_patch></update>
    <VariableInsert>{"world":{"place":"road","old":1}}</VariableInsert>
    <VariableEdit>{"world":{"place":"gate"}}</VariableEdit>
    <VariableDelete>{"world":{"old":true}}</VariableDelete>""")
    assert state == {"world":{"bag":["key"],"coins":2,"place":"gate"}}


def test_fenced_patch_and_invalid_variable_data():
    from app.modules.stories.st_state import update
    fence = chr(96)*3
    state = update({}, '<JSONPatch>'+fence+'json\n[{"op":"replace","path":"/hp","value":7}]\n'+fence+'</JSONPatch>')
    update(state, '<VariableInsert>{"constructor":{"x":42}}</VariableInsert>')
    assert state == {"hp":7}


def test_alternate_greetings_keep_swipe_order():
    from app.modules.cards.st_parser import parse_st_card_bytes
    data = dict(name="Test", first_mes="home", alternate_greetings=["custom","", "story"])
    parsed = parse_st_card_bytes(json.dumps(dict(spec="chara_card_v2",data=data)).encode(), filename="card.json")
    assert parsed.alternate_greetings == ["custom", "", "story"]


def test_decimal_delta_keeps_display_precision():
    assert update({"temp": 36.7}, '<JSONPatch>[{"op":"delta","path":"/temp","value":-0.4}]</JSONPatch>')["temp"] == 36.3
