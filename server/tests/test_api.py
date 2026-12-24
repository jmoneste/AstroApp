from fastapi.testclient import TestClient
from astroapp.main import app
from astroapp.security import initialize_admin


def test_auth_inventory_and_calculation(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "state.sqlite"))
    monkeypatch.setenv("ASTROAPP_DATA", str(tmp_path))
    with TestClient(app) as client:
        assert client.get("/api/status").json()["configured"] is False
        assert client.get("/api/equipment").status_code == 401
        initialize_admin("test-password-long-enough")
        assert client.post("/api/login", json={"password": "wrong"}).status_code == 401
        assert client.post("/api/login", json={"password": "test-password-long-enough"}).status_code == 200
        assert client.post("/api/equipment", headers={"origin": "https://other.example"}, json={"category":"Telescope", "model":"Test"}).status_code == 403
        item = {"category":"Telescope", "manufacturer":"", "model":"Test", "properties":{}}
        created = client.post("/api/equipment", json=item)
        assert created.status_code == 201
        item_id = created.json()["id"]
        assert len(client.get("/api/equipment").json()) == 1
        assert client.put(f"/api/equipment/{item_id}", json={**item, "model":"Changed"}).status_code == 200
        assert client.get("/api/equipment").json()[0]["model"] == "Changed"
        assert client.delete(f"/api/equipment/{item_id}").status_code == 200
        assert client.post("/api/calculations/telescope", json={"aperture_mm":0,"focal_length_mm":100}).status_code == 422
        with client.websocket_connect("/api/events") as ws:
            assert ws.receive_json()["type"] == "server_status"
        assert client.post("/api/logout").status_code == 200
        assert client.get("/api/equipment").status_code == 401


def test_initial_inventory_import_is_explicit_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "state.sqlite"))
    monkeypatch.setenv("ASTROAPP_DATA", str(tmp_path))
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        client.post("/api/login", json={"password": "test-password-long-enough"})
        assert client.get("/api/equipment").json() == []
        assert client.post("/api/equipment/import-initial").status_code == 201
        items = client.get("/api/equipment").json()
        assert len([i for i in items if i["model"] == "RedCat 71"]) == 1
        assert {i["model"]: i["properties"]["focal_length_mm"] for i in items if i["model"].startswith("V ") and i["manufacturer"] == "Askar" and i["category"] == "Telescope"} == {
            "V 60 mm + Reducer":270, "V 60 mm + Flattener":360, "V 60 mm + Extender":446,
            "V 80 mm + Reducer":384, "V 80 mm + Flattener":495, "V 80 mm + Extender":600,
        }
        assert len([i for i in items if i["model"] == "ASI294MM Pro"]) == 1
        scopes = [i for i in items if i["model"]=="RedCat 71"]
        assert all(scope["properties"]["focal_length_mm"]==348 for scope in scopes)
        assert all(i["properties"] == {} for i in items if i["category"]=="Mount")
        assert client.post("/api/equipment/import-initial").status_code == 409


def test_read_only_telemetry_marks_unsupported_values(tmp_path, monkeypatch):
    from astroapp import local_indi
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "state.sqlite"))
    async def fake_get(url, path):
        if path.endswith("/connected"):
            return True
        raise ValueError("Not implemented")
    monkeypatch.setattr(local_indi, "get", fake_get)
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        client.post("/api/login", json={"password":"test-password-long-enough"})
        sid = client.get("/api/servers").json()[0]["id"]
        result = client.get(f"/api/servers/{sid}/devices/camera/0")
        assert result.status_code == 200
        assert result.json()["readings"]["connected"]["value"] is True
        assert result.json()["readings"]["camerastate"]["error"] == "Not implemented"
        assert client.get(f"/api/servers/{sid}/devices/invalid/0").status_code == 404


def test_roles_and_password_revocation(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "state.sqlite"))
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        client.post("/api/login", json={"password": "test-password-long-enough"})
        for role in ("viewer", "operator"):
            assert client.post("/api/accounts", json={
                "username": role, "password": "tester-long-password", "role": role
            }).status_code == 201
        client.post("/api/logout")
        assert client.post("/api/login", json={"username":"viewer","password":"tester-long-password"}).status_code == 200
        assert client.get("/api/me").json()["role"] == "viewer"
        assert client.post("/api/acquisition/cancel-all").status_code == 403
        assert client.get("/api/accounts").status_code == 403
        assert client.get("/api/images").status_code == 200
        assert client.post("/api/calculations/telescope", json={"aperture_mm":100,"focal_length_mm":500}).status_code == 200
        old_token = client.cookies["astro_session"]
        client.post("/api/login", json={"username":"viewer","password":"tester-long-password"})
        assert client.post("/api/account/password", json={
            "current_password":"tester-long-password","new_password":"replacement-secure-password"
        }).status_code == 200
        assert client.get("/api/me", headers={"Cookie": f"astro_session={old_token}"}).status_code == 401
        assert client.post("/api/login", json={"username":"operator","password":"tester-long-password"}).status_code == 200
        assert client.post("/api/acquisition/cancel-all").status_code == 200
        assert client.get("/api/local/serial-ports").status_code == 200


def test_telescope_parameters_recalculate_on_inventory_update(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "state.sqlite"))
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        client.post("/api/login", json={"password":"test-password-long-enough"})
        item = {"category":"Telescope","model":"Fixture", "properties":{"aperture_mm":100,"focal_length_mm":500}}
        ident = client.post("/api/equipment", json=item).json()["id"]
        before = client.get("/api/equipment").json()[0]["properties"]["derived"]
        item["properties"]["aperture_mm"] = 200
        assert client.put(f"/api/equipment/{ident}", json=item).status_code == 200
        after = client.get("/api/equipment").json()[0]["properties"]["derived"]
        assert before["dawes_arcsec"] == 2*after["dawes_arcsec"]
        item["properties"]["aperture_mm"] = 0
        assert client.put(f"/api/equipment/{ident}", json=item).status_code == 422


def test_camera_gain_defaults_backfill_existing_inventory(tmp_path, monkeypatch):
    import json
    from astroapp.database import connection, migrate
    from astroapp.inventory_seed import backfill_verified_optics, verified_optics

    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "state.sqlite"))
    migrate()
    cameras = [
        ("Player One", "Xena-M", {}, 150),
        ("ZWO", "ASI715MC", {}, 35),
        ("ZWO", "ASI174MM", {"gain": 0}, 0),
        ("ZWO", "ASI120MM Mini", {"gain": None}, 29),
    ]
    with connection() as db:
        db.execute("INSERT INTO app_metadata VALUES('verified_optics_0_4_1','1')")
        db.executemany("INSERT INTO equipment(category,manufacturer,model,properties) VALUES('Camera',?,?,?)",
                       [(maker, model, json.dumps(props)) for maker, model, props, _ in cameras])
    backfill_verified_optics()
    with connection() as db:
        assert [json.loads(row[0])["gain"] for row in db.execute("SELECT properties FROM equipment ORDER BY id")] == [
            expected for _, _, _, expected in cameras
        ]
    defaults = verified_optics("ZWO", "ASI174MM")
    assert defaults["gain"] == 189
    assert defaults["gain_source"] == "User supplied"


def test_offline_catalog_designations(tmp_path, monkeypatch):
    import re
    from astroapp.database import connection

    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path/"state.sqlite"))
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        client.post("/api/login",json={"password":"test-password-long-enough"})
        def search(query):
            result=client.get("/api/catalog/objects",params={"q":query})
            assert result.is_success,result.text
            return {row["name"] for row in result.json()}
        assert search("Messier 42")=={"NGC1976"}
        assert search("NGC 2244")=={"NGC2239"}
        assert search("IC 0342")=={"IC0342"}
        assert search("Caldwell-092")=={"NGC3372"}
        assert search("C 1")=={"NGC0188"}
        assert search("M1")=={"NGC1952"}
        assert search("Caldwell 14")=={"C014","NGC0869","NGC0884"}
        assert search("M102")=={"NGC5457","NGC5866"}
        with connection() as db:
            values=" ".join(row[0]+" "+row[1] for row in db.execute("SELECT name,aliases FROM celestial_objects"))
        assert set(map(int,re.findall(r"\bC0*(\d+)\b",values))) >= set(range(1,110))


def test_oag_focal_length_follows_main_telescope(tmp_path, monkeypatch):
    import time
    from astroapp.database import connection

    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path/"state.sqlite"))
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        client.post("/api/login", json={"password":"test-password-long-enough"})
        scope = client.post("/api/equipment", json={"category":"Telescope", "model":"Main scope",
                                                     "properties":{"focal_length_mm":750}}).json()["id"]
        oag = client.post("/api/equipment", json={"category":"OAG", "model":"Off-axis fixture", "properties":{}}).json()["id"]
        with connection() as db:
            guide = db.execute(
                "INSERT INTO guide_profiles(name,camera,mount,settings,modified) VALUES(?,?,?,?,?)",
                ("OAG fixture", 2, 3, '{"focal_length":200}', time.time()),
            ).lastrowid
        response = client.post("/api/profiles",json={
            "name":"OAG rig","slots":{"guide":2,"mount":3},"telescope_id":scope,"guide_scope_id":oag,
            "guiding_profile_id":guide,"location":{"latitude":10,"longitude":-84,"elevation":100},"minimum_altitude":20,
        })
        assert response.status_code == 201, response.text
        assert response.json()["guide_scope_id"] == oag
        with connection() as db:
            assert db.execute("SELECT json_extract(settings,'$.focal_length') FROM guide_profiles WHERE id=?",
                              (guide,)).fetchone()[0] == 750


def test_login_bypass_requires_opt_in_and_revokes_bypass_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "state.sqlite"))
    monkeypatch.setenv("ASTROAPP_DATA", str(tmp_path))
    with TestClient(app) as admin:
        guest = TestClient(app)
        assert guest.post("/api/login/bypass").status_code == 401
        initialize_admin("test-password-long-enough")
        assert guest.post("/api/login/bypass").status_code == 401
        path = "/api/settings/login-bypass"
        assert guest.put(path, json={"enabled": True}).status_code == 401
        assert admin.post("/api/login", json={"password": "test-password-long-enough"}).status_code == 200
        assert admin.put(path, json={"enabled": True}).json()["enabled"] is True
        assert guest.post("/api/login/bypass", headers={"origin": "https://other.example"}).status_code == 403
        assert guest.post("/api/login/bypass").status_code == 200
        assert guest.get("/api/me").json()["role"] == "administrator"
        assert guest.put(path, json={"enabled": False}).json()["signed_out"] is True
        assert admin.get("/api/me").status_code == 200
        assert guest.get("/api/me").status_code == 401
        assert guest.post("/api/login/bypass").status_code == 401


def test_hyperstar_upgrade_and_profile_effective_focal_length(tmp_path, monkeypatch):
    from astroapp.database import connection, migrate
    from astroapp.inventory_seed import backfill_verified_optics
    from astroapp.acquisition import telescope_metadata

    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "state.sqlite"))
    migrate()
    with connection() as db:
        db.execute("INSERT INTO app_metadata VALUES('initial_inventory_imported','1')")
        scope = db.execute("INSERT INTO equipment(category,manufacturer,model,properties) VALUES('Telescope','Celestron','8SE',?)",
                           ('{"aperture_mm":203.2,"focal_length_mm":2032}',)).lastrowid
    backfill_verified_optics()
    backfill_verified_optics()
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        client.post("/api/login",json={"password":"test-password-long-enough"})
        choices=[item for item in client.get("/api/equipment").json() if item["category"]=="HyperStar"]
        assert len(choices)==1
        accessory=choices[0]
        multiplier=accessory["properties"]["multiplier"]
        result=client.post("/api/profiles",json={"name":"HyperStar rig","slots":{},"telescope_id":scope,
            "optical_accessory_id":accessory["id"],"optical_multiplier":multiplier,
            "location":{"latitude":10,"longitude":-84,"elevation":100},"minimum_altitude":20})
        assert result.status_code==201,result.text
        assert telescope_metadata(scope,result.json()["optical_multiplier"])["FOCALLEN"]==390


def test_duplicate_equipment_and_filter_inventory(tmp_path, monkeypatch):
    from astroapp import filter_settings
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "state.sqlite"))
    monkeypatch.setenv("ASTROAPP_DATA", str(tmp_path))
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        client.post("/api/login", json={"password":"test-password-long-enough"})
        item = {"category":"Filter","manufacturer":"Antlia","model":"H-alpha","properties":{"narrowband":True}}
        created = client.post("/api/equipment",json=item)
        assert created.status_code == 201
        ident = created.json()["id"]
        assert client.post("/api/equipment",json={**item,"model":" h-ALPHA "}).status_code == 409
        slots = filter_settings.from_inventory([ident,None],[12345,999])
        assert slots == [
            {"name":"Antlia H-alpha","filter_id":ident,"position":12345,"narrowband":True},
            {"name":"NONE","filter_id":None,"position":None,"narrowband":False},
        ]
        filter_settings.save(2, slots)
        assert filter_settings.read(2,["Antlia H-alpha","NONE"]) == slots
        assert filter_settings.read(2,["Different filter","NONE"])[0]["position"] is None


def test_duplicate_migration_keeps_profile_references(tmp_path, monkeypatch):
    import json
    from astroapp.database import connection, migrate
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "state.sqlite"))
    migrate()
    with connection() as db:
        db.execute("DROP INDEX equipment_model_unique")
        db.execute("DELETE FROM schema_migrations WHERE version=17")
        for ident, props in [(10,{"focal_length_mm":400}),(11,{"aperture_mm":80})]:
            db.execute("INSERT INTO equipment VALUES(?,'Telescope','Maker','Scope',?)",(ident,json.dumps(props)))
        db.execute("INSERT INTO rig_profiles(name,configuration) VALUES('Test',?)",(json.dumps({"telescope_id":11}),))
    migrate()
    with connection() as db:
        rows=db.execute("SELECT id,properties FROM equipment").fetchall()
        assert len(rows)==1 and rows[0]["id"]==10
        assert json.loads(rows[0]["properties"]) == {"focal_length_mm":400,"aperture_mm":80}
        assert json.loads(db.execute("SELECT configuration FROM rig_profiles").fetchone()[0])["telescope_id"]==10
