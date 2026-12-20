"""User-provided inventory labels; deliberately does not invent specifications."""
ASKAR_V = (
    ("V 60 mm + Reducer", 60, 270),
    ("V 60 mm + Flattener", 60, 360),
    ("V 60 mm + Extender", 60, 446),
    ("V 80 mm + Reducer", 80, 384),
    ("V 80 mm + Flattener", 80, 495),
    ("V 80 mm + Extender", 80, 600),
)
HYPERSTAR_8 = ("HyperStar", "Starizona", "HyperStar 8 v4 (C8)")

ITEMS = [
    HYPERSTAR_8,
    ("Telescope", "Celestron", "RASA 8"), ("Telescope", "Celestron", "8SE"),
    *(("Telescope", "Askar", name) for name, _, _ in ASKAR_V),
    ("Telescope", "Askar", "140 APO"), ("Telescope", "William Optics", "RedCat 71"),
    ("Telescope", "William Optics", "ZenithStar 61 II"), ("Camera lens", "Rokinon", "135 mm f/2"), ("Telescope", "Lunt", "LS50"),
    ("Main camera", "ZWO", "ASI2600MC Pro"), ("Main camera", "ZWO", "ASI533MC Pro"), ("Main camera", "ZWO", "ASI294MC Pro"),
    *[("Main camera", "ZWO", "ASI294MM Pro") for _ in range(3)], ("Main camera", "ZWO", "ASI715MC"),
    ("Main camera", "Player One", "Poseidon C"), ("Main camera", "Player One", "Poseidon-M Pro"), ("Main camera", "Player One", "Apollo M Mini"),
    ("Guide camera", "ZWO", "ASI174MM"), ("Guide camera", "ZWO", "ASI120MM Mini"), ("Guide camera", "Player One", "Xena"),
    ("Guide scope", "Svbony", "30 mm guide scope"), ("Guide scope", "Svbony", "60 mm guide scope"), ("Guide scope", "Orion", "CT80"), ("OAG", "Player One", "OAG"),
    ("Mount", "ZWO", "AM5"), ("Mount", "Sky-Watcher", "EQ6-R Pro"), ("Mount", "Celestron", "AVX"), ("Mount", "JUWEI", "17"),
    ("Filter", "Antlia", "ALP-T 5 nm"), ("Filter", "Antlia", "Triband Ultra F2"), ("Filter", "IDAS", "NBZ II"), ("Filter", "Astronomik", "CLS v2"),
    ("Filter", "IDAS", "LPS-P3"), ("Filter", "Svbony", "SV220"), ("Filter", "Svbony", "H-alpha 7 nm"), ("Filter", "ZWO", "LRGB"), ("Filter", "Baader", "RGB"),
    ("Accessory", "Askar", "V reducers, flatteners and extenders"), ("Accessory", "Starizona", "C8 reducers and correctors"), ("Accessory", "William Optics", "61A flattener"),
    ("Focuser", "ZWO", "EAF"),
]

# Only exact models whose manufacturer specifications were checked.
OPTICS = {
    (HYPERSTAR_8[1], HYPERSTAR_8[2]): {
        "multiplier": 390 / 2032, "effective_focal_length_mm": 390, "effective_focal_ratio": 1.9,
        "source": "https://starizona.com/collections/starizona-optics/products/hyperstar-8-v4",
        "compatibility": "Fastar-compatible Celestron C8 and EdgeHD 8; C8-specific optical assembly."},
    ("William Optics", "RedCat 71"): {
        "aperture_mm":71, "focal_length_mm":348, "source":"https://williamoptics.com/products/redcat-71"},
    ("ZWO", "ASI294MC Pro"): {
        "pixel_um":4.63, "sensor_width_mm":19.1, "sensor_height_mm":13,
        "source":"https://us.zwoastro.com/products/asi294"},
    ("ZWO", "ASI294MM Pro"): {
        "pixel_um":2.3, "sensor_width_mm":19.1, "sensor_height_mm":13,
        "source":"https://us.zwoastro.com/products/asi294",
        "pixel_mode":"2.3 µm in the vendor's unlocked Bin 1 mode. Use binning 2 for the standard mode."},
    ("ZWO", "ASI174MM"): {
        "pixel_um":5.86, "sensor_width_mm":11.3, "sensor_height_mm":7.1,
        "source":"https://us.zwoastro.com/products/asi174mm-mono"},
    ("ZWO", "ASI120MM Mini"): {
        "pixel_um":3.75, "sensor_width_mm":4.8, "sensor_height_mm":3.6,
        "source":"https://i.zwoastro.com/zwo-website/manuals/ZWO_ASIMini_Manual_EN.pdf"},
}

OPTICS.update({
    ("Celestron","RASA 8"):dict(aperture_mm=203,focal_length_mm=400,source="https://www.celestron.com/products/8-rowe-ackermann-schmidt-astrograph-rasa-8-imaging-kit"),
    ("Celestron","8SE"):dict(aperture_mm=203.2,focal_length_mm=2032,source="https://www.celestron.com/products/nexstar-8se-computerized-telescope"),
    ("Askar","V 60 mm"):dict(aperture_mm=60,focal_length_mm=360,source="https://www.sharpstar-optics.com/Products_1/75.html"),
    ("Askar","V 80 mm"):dict(aperture_mm=80,focal_length_mm=500,source="https://www.sharpstar-optics.com/Products_1/75.html"),
    ("Askar","140 APO"):dict(aperture_mm=140,focal_length_mm=980,source="https://www.sharpstar-optics.com/Products_1/90.html"),
    ("William Optics","ZenithStar 61 II"):dict(aperture_mm=61,focal_length_mm=360,source="https://support.williamoptics.com/products/zenithstar-61-ii"),
    ("Rokinon","135 mm f/2"):dict(focal_length_mm=135,source="https://rokinon.com/collections/canon-ef/products/135mm-f2-0-full-frame-telephoto"),
    ("Lunt","LS50"):dict(aperture_mm=50,focal_length_mm=350,source="https://luntsolarsystems.com/products/lunt-ls50tha-standard-kit"),
    ("Orion","CT80"):dict(aperture_mm=80,focal_length_mm=400,source="https://www.youtube.com/watch?v=nAV2X8L2uSc"),
    ("Player One","Xena"):dict(pixel_um=5.86,sensor_width_mm=11.3,sensor_height_mm=7.1,source="https://player-one-astronomy.com/download/Product%20specification%20manual/Xena-M%20Camera%20Manual.pdf"),
    ("Svbony","30 mm guide scope"):dict(focal_length_mm=120,source="https://v3site.svbony.com/sv165-mini-guider-scope/"),
    ("Svbony","60 mm guide scope"):dict(focal_length_mm=240,source="https://m.svbony.com/sv106/"),
    ("ZWO","ASI2600MC Pro"):dict(pixel_um=3.76,sensor_width_mm=23.5,sensor_height_mm=15.7,gain=100,source="https://www.zwoastro.com/product/new-asi2600mm-mc-pro/"),
    ("ZWO","ASI533MC Pro"):dict(pixel_um=3.76,sensor_width_mm=11.31,sensor_height_mm=11.31,gain=100,source="https://i.zwoastro.com/wp-content/uploads/2024/07/9f26af0bec5c60ea84107dfec8314859.pdf"),
    ("ZWO","ASI715MC"):dict(pixel_um=1.45,sensor_width_mm=5.602,sensor_height_mm=3.178,source="https://i.zwoastro.com/wp-content/uploads/2024/01/dc47667de780f2f3639de01f8f015bae.pdf"),
    ("Player One","Poseidon-M Pro"):dict(pixel_um=3.76,sensor_width_mm=23.5,sensor_height_mm=15.7,gain=125,source="https://player-one-astronomy.com/product/poseidon-m-pro-imx571-usb3-0-mono-cooled-camera/"),
    ("Player One","Poseidon C"):dict(pixel_um=3.76,sensor_width_mm=23.5,sensor_height_mm=15.7,gain=125,source="https://player-one-astronomy.com/product/poseidon-c-pro-imx571-usb3-0-color-cooled-camera/"),
    ("Player One","Apollo M Mini"):dict(pixel_um=4.5,sensor_width_mm=8.75,sensor_height_mm=6.6,gain=72,source="https://player-one-astronomy.com/product/apollo-m-mini-imx429/"),
})
OPTICS.update({("Askar", name): dict(aperture_mm=aperture, focal_length_mm=focal,
                                     source="User supplied Askar V configurations")
               for name, aperture, focal in ASKAR_V})
OPTICS["ZWO","ASI294MC Pro"].update(gain=120)
OPTICS["ZWO","ASI294MM Pro"].update(gain=120)


USER_GAINS = {
    ("Player One", "Xena"): 150,
    ("ZWO", "ASI715MC"): 35,
    ("ZWO", "ASI174MM"): 189,
    ("ZWO", "ASI120MM Mini"): 29,
}
MODEL_ALIASES = {
    ("Player One", "Xena-M"): ("Player One", "Xena"),
    ("ZWO", "ASI715"): ("ZWO", "ASI715MC"),
}


def verified_optics(manufacturer, model, current=None):
    from .calculations import telescope
    key = MODEL_ALIASES.get((manufacturer, model), (manufacturer, model))
    defaults = OPTICS.get(key, {})
    props = {**defaults, **(current or {})}
    if key in USER_GAINS and props.get("gain") is None:
        props["gain"] = USER_GAINS[key]
        props["gain_source"] = "User supplied"
    if "aperture_mm" in defaults and "derived" not in props:
        if props.get("aperture_mm") and props.get("focal_length_mm"):
            try:
                props["derived"]=telescope(float(props["aperture_mm"]),float(props["focal_length_mm"]))
            except (ValueError,TypeError):
                pass
    return props


def upgrade_initial_inventory(db):
    import json
    if not db.execute("SELECT 1 FROM app_metadata WHERE key='initial_inventory_imported'").fetchone():
        return
    if not db.execute("INSERT OR IGNORE INTO app_metadata VALUES('askar_v_combinations_v1','1')").rowcount:
        return
    for model, aperture, _ in ASKAR_V:
        if db.execute("SELECT 1 FROM equipment WHERE manufacturer='Askar' AND model=?", (model,)).fetchone():
            continue
        legacy = db.execute("SELECT id,properties FROM equipment WHERE manufacturer='Askar' AND model=? ORDER BY id LIMIT 1",
                            (f"V {aperture} mm",)).fetchone() if model.endswith("Flattener") else None
        props = json.loads(legacy["properties"]) if legacy else {}
        for key in ("aperture_mm", "focal_length_mm", "derived", "source"):
            props.pop(key, None)
        updated = json.dumps(verified_optics("Askar", model, props))
        if legacy:
            db.execute("UPDATE equipment SET model=?,properties=? WHERE id=?", (model, updated, legacy["id"]))
        else:
            db.execute("INSERT INTO equipment(category,manufacturer,model,properties) VALUES('Telescope','Askar',?,?)",
                       (model, updated))
    originals = {}
    for row in db.execute("""SELECT id,properties FROM equipment WHERE category='Telescope'
                          AND manufacturer='William Optics' AND model='RedCat 71' ORDER BY id""").fetchall():
        props = json.loads(row["properties"])
        canonical = verified_optics("William Optics", "RedCat 71")
        if props != canonical and props != {}:
            continue
        if not originals:
            originals["id"] = row["id"]
            continue
        keep, remove = originals["id"], row["id"]
        db.execute("""UPDATE rig_profiles SET configuration=json_set(configuration,'$.telescope_id',?)
                      WHERE json_extract(configuration,'$.telescope_id')=?""", (keep, remove))
        db.execute("""UPDATE acquisition_jobs SET plan=json_set(plan,'$.telescope_id',?)
                      WHERE json_extract(plan,'$.telescope_id')=? AND state IN ('SCHEDULED','PAUSED')""", (keep, remove))
        db.execute("DELETE FROM equipment WHERE id=?", (remove,))


def backfill_verified_optics():
    import json
    from .database import connection

    with connection() as db:
        upgrade_initial_inventory(db)
        # Add the supplied C8 HyperStar to inventories imported before this release.
        if db.execute("SELECT 1 FROM app_metadata WHERE key='initial_inventory_imported'").fetchone():
            if db.execute("INSERT OR IGNORE INTO app_metadata VALUES('hyperstar_8_inventory_v1','1')").rowcount:
                if not db.execute("SELECT 1 FROM equipment WHERE category=? AND manufacturer=? AND model=?",HYPERSTAR_8).fetchone():
                    db.execute("INSERT INTO equipment(category,manufacturer,model,properties) VALUES(?,?,?,?)",
                               (*HYPERSTAR_8,json.dumps(verified_optics(*HYPERSTAR_8[1:]))))
        claimed=db.execute("INSERT OR IGNORE INTO app_metadata VALUES('equipment_defaults_0_4_2','1')")
        if not claimed.rowcount:
            return
        for manufacturer,model in (*OPTICS, *MODEL_ALIASES):
            rows=db.execute("SELECT id,properties FROM equipment WHERE manufacturer=? AND model=?",
                            (manufacturer,model)).fetchall()
            for row in rows:
                props=verified_optics(manufacturer,model,json.loads(row["properties"]))
                db.execute("UPDATE equipment SET properties=? WHERE id=?",(json.dumps(props),row["id"]))
