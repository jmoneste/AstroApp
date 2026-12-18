"""Native guiding history and PHD2 guide-log interchange."""
import csv
import io
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from fastapi.responses import Response

from .database import connection


def sessions():
    with connection() as db:
        rows = db.execute("""SELECT s.*,p.name AS profile,
            (SELECT count(*) FROM guide_samples WHERE session_id=s.id) AS samples,
            (SELECT count(*) FROM guide_events WHERE session_id=s.id AND event='drop') AS dropped
            FROM guide_sessions s JOIN guide_profiles p ON p.id=s.profile_id
            ORDER BY s.started DESC""").fetchall()
    return [dict(row) for row in rows]


def load(ident):
    with connection() as db:
        session = db.execute("""SELECT s.*,p.name AS profile FROM guide_sessions s
            JOIN guide_profiles p ON p.id=s.profile_id WHERE s.id=?""", (ident,)).fetchone()
        if not session:
            raise HTTPException(404, "Guiding session not found")
        samples = [json.loads(row[0]) for row in db.execute(
            "SELECT payload FROM guide_samples WHERE session_id=? ORDER BY utc", (ident,))]
        events = [dict(row) for row in db.execute(
            "SELECT utc,event,detail FROM guide_events WHERE session_id=? ORDER BY utc", (ident,))]
    return dict(session), samples, events


def inspect(ident):
    session, samples, events = load(ident)
    count = len(samples)
    return {**session, "samples": count, "dropped": sum(e["event"] == "drop" for e in events),
            "history": samples[::max(1, (count+1999)//2000)],
            "rms": {axis: (sum(s[axis]**2 for s in samples)/count)**.5 if count else None
                    for axis in ("ra", "dec")},
            "events": [e for e in events if e["event"] != "drop"][-500:]}


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def export(ident):
    session, samples, events = load(ident)
    scale = session["image_scale"] or 1.0
    output = io.StringIO()
    output.write("PHD2 version 2.6.13, Log version 2.5\n"
                 "INFO: AstroApp native guider export, timestamps UTC\n")
    output.write(f"Guiding Begins at {stamp(session['started'])}\n")
    output.write(f"Pixel scale = {scale:.6f} arc-sec/px, Binning = 1\n")
    output.write("Mount = AstroApp, connected = 1\n")
    if not session["image_scale"]:
        output.write("INFO: Legacy session. Distances normalized to one arcsecond per export pixel. Camera scale unavailable.\n")
    output.write("INFO: Unrecorded sensor displacement and star mass are blank.\n")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow("Frame,Time,mount,dx,dy,RARawDistance,DECRawDistance,RAGuideDistance,DECGuideDistance,RADuration,RADirection,DECDuration,DECDirection,XStep,YStep,StarMass,SNR,ErrorCode,ErrorDescription".split(","))
    frame = 0
    for row in sorted(samples+events, key=lambda row: row["utc"]):
        entry = row.get("event")
        if entry and entry != "drop":
            output.write(f"INFO: {stamp(row['utc'])} {row['detail'].replace(chr(10), ' ')}\n")
            continue
        frame += 1
        elapsed = round(row["utc"]-session["started"], 3)
        if entry == "drop":
            writer.writerow([frame, elapsed, "DROP", *([""]*14), 2, "No usable guide stars"])
            continue
        ra, dec = row.get("ra_ms", 0), row.get("dec_ms", 0)
        writer.writerow([frame, elapsed, "Mount", row.get("dx",""), row.get("dy",""),
                         row["ra"]/scale, row["dec"]/scale,
                         row.get("ra_correction",0)/scale, row.get("dec_correction",0)/scale,
                         abs(ra), "W" if ra>=0 else "E", abs(dec), "N" if dec>=0 else "S",
                         "", "", "", row.get("snr",""), 0, ""])
    end = session["ended"] or max([session["started"]]+[row["utc"] for row in samples+events])
    output.write(f"Guiding Ends at {stamp(end)}\nLog closed at {stamp(end)}\n")
    return Response(output.getvalue(), media_type="text/plain",
                    headers={"Content-Disposition": f'attachment; filename="PHD2_GuideLog_AstroApp_{ident}.txt"'})
