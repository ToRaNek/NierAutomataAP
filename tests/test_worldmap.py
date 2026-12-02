from nier_automata.data import worlddb as db
from nier_automata.game import worldmap as wm


def test_location_position_for_named_checks():
    c, p, a = db.CHESTS[0], db.PICKUPS[0], db.ACCESS_POINTS[0]
    assert db.location_position(c["name"]) == tuple(c["pos"])
    assert db.location_position(p["name"]) == tuple(p["pos"])
    assert db.location_position(a["name"]) == tuple(a["pos"])
    assert db.location_position("Level 5") is None


def test_world_to_pixel_uses_map_origin_and_scale():
    m = wm.MapInfo(x0=-100.0, z0=-50.0, scale=2.0, width=400, height=300)
    assert m.to_pixel(-100.0, -50.0) == (0.0, 0.0)
    assert m.to_pixel(0.0, 50.0) == (50.0, 50.0)
    assert m.inside(0.0, 50.0) and not m.inside(5000.0, 0.0)


def test_markers_hints_first_then_remaining_checks():
    c0, c1 = db.CHESTS[0], db.CHESTS[1]
    hints = [("Grappin", "Niicotine", c1["name"]), ("X", "Bob", "Level 9")]     # Level : pas de position
    marks = wm.markers(hints, remaining={c0["name"], c1["name"], "Level 9"}, player=(1.0, 2.0, 3.0))
    kinds = [(m.kind, m.label) for m in marks]
    assert ("hint", f"Grappin (Niicotine) - {c1['name']}") in kinds
    assert ("check", c0["name"]) in kinds and ("check", c1["name"]) not in kinds     # deja en indice
    assert marks[-1].kind == "player" and (marks[-1].x, marks[-1].z) == (1.0, 3.0)
    assert not any("Level" in m.label for m in marks)


def test_map_shows_indoor_rooms_in_orange():
    # les salles interieures (grottes, sous-sols) sont dessinees en orange : un check de grotte tombe dessus
    import io
    import pytest
    Image = pytest.importorskip("PIL.Image")
    img = Image.open(io.BytesIO(wm.map_png())).convert("RGB")
    info = wm.load_info()
    cave = [c for c in db.CHESTS if "Deep Cave" in c["name"]]
    assert cave
    orange = 0
    for c in cave:
        px, py = info.to_pixel(c["pos"][0], c["pos"][2])
        r, g, b = img.getpixel((int(px), int(py)))
        orange += r > b + 40
    assert orange >= len(cave) * 0.8


def test_every_located_check_has_a_layer():
    for table in (db.CHESTS, db.PICKUPS, db.ACCESS_POINTS):
        for e in table:
            assert db.location_layer(e["name"]) in ("surface", "indoor")
    assert db.location_layer("Level 5") is None
    cave = next(c for c in db.CHESTS if "Deep Cave" in c["name"])
    assert db.location_layer(cave["name"]) == "indoor"
    assert db.location_layer("Access Point: City Ruins: Cave") == "indoor"
    assert db.location_layer("Access Point: Resistance Camp") == "surface"
    assert db.location_layer(next(c["name"] for c in db.CHESTS if c["area"] == "Desert Zone")) == "surface"


def test_markers_filtered_by_layer_keep_the_player():
    cave = next(c for c in db.CHESTS if "Deep Cave" in c["name"])
    city = next(c for c in db.CHESTS if c["area"] == "City Ruins")
    names = {cave["name"], city["name"]}
    hints = [("X", "Bob", cave["name"])]
    labels = lambda layer: [(m.kind, m.label) for m in wm.markers(hints, names, (1.0, 2.0, 3.0), layer)]
    assert ("check", city["name"]) in labels("surface") and not any(k == "hint" for k, _ in labels("surface"))
    assert any(k == "hint" for k, _ in labels("indoor")) and ("check", city["name"]) not in labels("indoor")
    assert len(labels("all")) == 3
    for layer in db.LAYERS:
        assert labels(layer)[-1][0] == "player"


def test_one_map_image_per_layer():
    import io
    import pytest
    Image = pytest.importorskip("PIL.Image")
    info = wm.load_info()
    sizes = {layer: Image.open(io.BytesIO(wm.map_png(layer))).size for layer in db.LAYERS}
    assert set(sizes.values()) == {(info.width, info.height)}
    # la carte "surface" n'a pas l'orange des interieurs : un coffre de grotte n'y tombe pas sur de l'orange
    surface = Image.open(io.BytesIO(wm.map_png("surface"))).convert("RGB")
    cave = [c for c in db.CHESTS if "Deep Cave" in c["name"]]
    orange = 0
    for c in cave:
        px, py = info.to_pixel(c["pos"][0], c["pos"][2])
        r, g, b = surface.getpixel((int(px), int(py)))
        orange += r > b + 40
    assert orange == 0


def test_hint_for_a_check_already_done_is_no_longer_drawn():
    # un testeur : "found hints stay visible on the map, which can be misleading"
    c0, c1 = db.CHESTS[0], db.CHESTS[1]
    hints = [("Grappin", "Niicotine", c1["name"]), ("Epee", "Bob", c0["name"])]
    marks = wm.markers(hints, remaining={c0["name"]}, player=None)              # c1 est deja ouvert
    assert [(m.kind, m.label) for m in marks] == [("hint", f"Epee (Bob) - {c0['name']}")]
