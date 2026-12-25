import base64
import io
import math
import re
from urllib.parse import quote
import requests
import json
import streamlit as st
from google import genai
from google.genai import types
from gtts import gTTS
from streamlit_js_eval import get_geolocation

MODEL = "gemini-3.5-flash-lite"

def metres(a, b, c, d):
    x = math.radians(d - b) * math.cos(math.radians((a + c) / 2))
    y = math.radians(c - a)
    return round(6371000 * math.hypot(x, y))

@st.cache_data(ttl=600)
def nearby(lat, lon):
    q = (f'[out:json][timeout:20];nwr(around:1500,{lat},{lon})'
         '[amenity~"^(hospital|pharmacy|place_of_worship|school|bank|fuel|police)$"][name];out center 60;')
    r = requests.post("https://overpass-api.de/api/interpreter", data={"data": q},
                      headers={"User-Agent": "MeinKahanHoon-hackathon"}, timeout=30)
    r.raise_for_status()
    out = []
    for e in r.json()["elements"]:
        p = e.get("center", e)
        tags = e["tags"]
        out.append((metres(lat, lon, p["lat"], p["lon"]), tags.get("name:ur", tags["name"]), tags["amenity"]))
    return sorted(out)[:8]

@st.cache_data(ttl=3600)
def find_place(name, lat, lon):
    r = requests.get("https://nominatim.openstreetmap.org/search",
                     params={"q": name, "format": "json", "limit": 8, "countrycodes": "pk", "accept-language": "ur",
                             "viewbox": f"{lon - 0.3},{lat + 0.3},{lon + 0.3},{lat - 0.3}"},
                     headers={"User-Agent": "MeinKahanHoon-hackathon"}, timeout=20)
    r.raise_for_status()
    found = [(metres(lat, lon, float(p["lat"]), float(p["lon"])), p["display_name"], p["lat"], p["lon"])
             for p in r.json()]
    return found

@st.cache_data(ttl=600)
def road_route(lat, lon, plat, plon):
    r = requests.get(f"https://router.project-osrm.org/route/v1/driving/{lon},{lat};{plon},{plat}",
                     params={"overview": "full", "geometries": "geojson"},
                     headers={"User-Agent": "MeinKahanHoon-hackathon"}, timeout=20)
    r.raise_for_status()
    best = r.json()["routes"][0]
    return best["distance"] / 1000, math.ceil(best["duration"] / 60), best["geometry"]["coordinates"]

def fare(km, key):
    rates = {"رکشہ": (100, 40), "ٹیکسی": (200, 80), "موٹر سائیکل": (70, 25)}  # example rates, not official
    kind = st.radio("سواری", list(rates), horizontal=True, key=f"kind-{key}")
    base = st.number_input("ابتدائی کرایہ (روپے)", 0, value=rates[kind][0], key=f"base-{key}-{kind}")
    per = st.number_input("فی کلومیٹر (روپے)", 0, value=rates[kind][1], key=f"per-{key}-{kind}")
    total = round((base + per * km) / 10) * 10
    st.markdown(f"### اندازاً کرایہ: {total} روپے")
    st.caption("یہ صرف اندازہ ہے، سرکاری کرایہ نہیں۔ سفر سے پہلے ڈرائیور سے طے کریں۔")

TURNS = {
    "left": ("بائیں مڑیں", "کیڼ لاس ته تاو شئ"),
    "right": ("دائیں مڑیں", "ښي لاس ته تاو شئ"),
    "straight": ("سیدھے چلیں", "مخامخ لاړ شئ"),
    "uturn": ("واپس مڑیں", "بېرته تاو شئ"),
    "round": ("گول چکر سے گزریں", "له څلورلارې دائرې تېر شئ"),
}

def step_text(step, i):
    kind, mod = step["maneuver"]["type"], step["maneuver"].get("modifier", "straight")
    if kind == "arrive":
        return ("آپ منزل پر پہنچ گئے", "تاسو خپل ځای ته ورسېدئ")[i]
    if kind in ("roundabout", "rotary"):
        turn = "round"
    else:
        turn = next((k for k in ("uturn", "left", "right") if k in mod), "straight")
    m = max(10, round(step["distance"] / 10) * 10)
    return (f"{TURNS[turn][0]}، پھر {m} میٹر چلیں", f"{TURNS[turn][1]}، بیا {m} متره لاړ شئ")[i]

@st.cache_data(ttl=600)
def route_steps(lat, lon, plat, plon):
    r = requests.get(f"https://router.project-osrm.org/route/v1/driving/{lon},{lat};{plon},{plat}",
                     params={"overview": "false", "steps": "true", "geometries": "geojson"},
                     headers={"User-Agent": "MeinKahanHoon-hackathon"}, timeout=20)
    r.raise_for_status()
    return r.json()["routes"][0]["legs"][0]["steps"]

@st.cache_data(show_spinner=False)
def google_voice(text):
    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    out = client.interactions.create(
        model="gemini-3.8-flash-lite-tts",
        input=[{"type": "user_input", "content": [{"type": "text", "text": text}]}],
        response_format={"type": "audio"},
        generation_config={"speech_config": [{"voice": "Kore"}]})
    return base64.b64decode(out.output_audio.data)

def guide(lat, lon, plat, plon, key, auto=False):
    st.subheader("راستہ سنیں / لاره واورئ")
    lang = st.radio("زبان", ["اردو", "پښتو"], horizontal=True, key=f"lang-{key}")
    if not (st.button("🔊 راستہ سنائیں", key=f"say-{key}") or auto):
        return
    try:
        steps = route_steps(round(lat, 4), round(lon, 4), plat, plon)
    except Exception:
        st.warning("راستہ نہیں مل سکا۔")
        return
    i = 0 if lang == "اردو" else 1
    lines = [step_text(s, i) for s in steps]
    if len(lines) > 12:
        lines = lines[:11] + [lines[-1]]
        st.caption("لمبا راستہ: صرف پہلے مراحل اور منزل سنائی جائے گی۔")
    for n, line in enumerate(lines, 1):
        st.markdown(f"{n}. {line}")
    try:
        st.audio(google_voice("۔ ".join(lines)), format="audio/wav", autoplay=True)
    except Exception as e:
        st.warning(f"آواز نہیں بن سکی ({type(e).__name__})۔")

NAV = """
<div dir="rtl" style="font-family:sans-serif;background:#fff;color:#111;padding:12px;border-radius:8px;text-align:center">
<button id="go" style="font-size:20px;padding:10px 24px">شروع کریں / پیل کړئ</button>
<p id="warn" style="font-size:24px;color:#c00"></p><p id="turn" style="font-size:28px"></p><p id="dist" style="font-size:20px"></p></div>
<script>
const path = __PATH__, wrong = __WRONG__, steps = __STEPS__, sounds = __SOUNDS__, player = new Audio();
let i = 1, warned = false, off = 0, lastAlert = 0;
const $ = id => document.getElementById(id);
function metres(a, b, c, d) {
  const r = Math.PI / 180;
  return 6371000 * Math.hypot((d - b) * r * Math.cos((a + c) / 2 * r), (c - a) * r);
}
function say(s) {
  if (sounds[s.kind]) { player.src = sounds[s.kind]; player.play().catch(() => {}); }
  else if (window.speechSynthesis) {
    const u = new SpeechSynthesisUtterance(s.text); u.lang = "__LANG__"; speechSynthesis.speak(u);
  }
}
function offRoute(lat, lon) {
  const k = Math.cos(lat * Math.PI / 180) * 111195;
  let best = Infinity;
  for (let n = 1; n < path.length; n++) {
    const ax = (path[n-1][0] - lon) * k, ay = (path[n-1][1] - lat) * 111195;
    const dx = (path[n][0] - lon) * k - ax, dy = (path[n][1] - lat) * 111195 - ay;
    const t = Math.max(0, Math.min(1, -(ax * dx + ay * dy) / (dx * dx + dy * dy || 1)));
    best = Math.min(best, Math.hypot(ax + t * dx, ay + t * dy));
  }
  return best;
}
$("go").onclick = () => {
  $("go").hidden = true;
  const awake = () => navigator.wakeLock?.request("screen").catch(() => $("dist").textContent = "Screen: ON");
  awake();
  document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && awake());
  if (!steps[i]) return;
  $("turn").textContent = steps[i].text;
  say(steps[i]);
  navigator.geolocation.watchPosition(g => {
    if (!steps[i]) return;
    if (g.coords.accuracy < 60) off = offRoute(g.coords.latitude, g.coords.longitude) > 100 ? off + 1 : 0;
    $("warn").textContent = off >= 3 ? wrong.text : "";
    if (off >= 3 && Date.now() - lastAlert > 30000) { lastAlert = Date.now(); say(wrong); return; }
    const d = metres(g.coords.latitude, g.coords.longitude, steps[i].lat, steps[i].lon);
    $("dist").textContent = Math.round(d) + " m";
    if (d < 80 && !warned) { warned = true; say(steps[i]); }
    if (d < 25) {
      i++; warned = false;
      if (steps[i]) { $("turn").textContent = steps[i].text; say(steps[i]); }
    }
  }, () => $("dist").textContent = "GPS", {enableHighAccuracy: true});
};
</script>
"""

def turn_kind(step):
    kind, mod = step["maneuver"]["type"], step["maneuver"].get("modifier", "straight")
    if kind == "arrive":
        return "arrive"
    if kind in ("roundabout", "rotary"):
        return "round"
    return next((k for k in ("uturn", "left", "right") if k in mod), "straight")

def live_nav(lat, lon, plat, plon, key):
    if not st.toggle("🧭 لائیو رہنمائی / ژوندۍ لارښوونه", key=f"nav-{key}"):
        return
    lang = st.radio("زبان", ["اردو", "پښتو"], horizontal=True, key=f"navlang-{key}")
    i = 0 if lang == "اردو" else 1
    try:
        raw = route_steps(round(lat, 4), round(lon, 4), plat, plon)
    except Exception:
        st.warning("راستہ نہیں مل سکا۔")
        return
    phrases = {k: v[i] for k, v in TURNS.items()}
    phrases["arrive"] = ("آپ منزل پر پہنچ گئے", "تاسو خپل ځای ته ورسېدئ")[i]
    steps = [{"kind": turn_kind(x), "text": phrases[turn_kind(x)],
              "lat": x["maneuver"]["location"][1], "lon": x["maneuver"]["location"][0]} for x in raw]
    wrong = ("آپ غلط راستے پر جا رہے ہیں", "تاسو په غلطه لاره روان یاست")[i]
    phrases["wrong"] = wrong
    path = [c for x in raw for c in x["geometry"]["coordinates"]]
    sounds = {}
    with st.spinner("آواز تیار ہو رہی ہے..."):
        for kind in {x["kind"] for x in steps} | {"wrong"}:
            try:
                sounds[kind] = "data:audio/wav;base64," + base64.b64encode(google_voice(phrases[kind])).decode()
            except Exception:
                pass
    if len(sounds) < len({x["kind"] for x in steps} | {"wrong"}):
        st.caption("کچھ آوازیں تیار نہیں ہوئیں؛ ایک منٹ بعد دوبارہ کوشش کریں۔")
    st.iframe(NAV.replace("__PATH__", json.dumps(path)).replace("__WRONG__", json.dumps({"kind": "wrong", "text": wrong})).replace("__STEPS__", json.dumps(steps)).replace("__SOUNDS__", json.dumps(sounds))
                    .replace("__LANG__", "ur-PK" if i == 0 else "ps-AF"), height=290)
    st.caption("راستہ چھوٹنے پر نیا راستہ خود نہیں بنتا۔ فون ڈرائیور نہیں، مسافر دیکھے۔")

def show_route(lat, lon, plat, plon, key="dest", auto=False):
    try:
        km, mins, line = road_route(round(lat, 4), round(lon, 4), plat, plon)
    except Exception:
        st.info("سڑک کا راستہ ابھی دستیاب نہیں۔ نیچے والا بٹن استعمال کریں۔")
        return
    st.markdown(f"**سڑک کا فاصلہ:** {km:.1f} کلومیٹر")
    st.markdown(f"**گاڑی سے اندازاً وقت:** {mins} منٹ")
    fare(km, key)
    guide(lat, lon, plat, plon, key, auto)
    live_nav(lat, lon, plat, plon, key)
    st.link_button("🧭 نیویگیشن شروع کریں",
                   "https://www.google.com/maps/dir/?api=1"
                   f"&destination={plat},{plon}&travelmode=driving&dir_action=navigate")
    speak(f"فاصلہ {km:.1f} کلومیٹر ہے، اور اندازاً وقت {mins} منٹ ہے۔")
    st.map({"lat": [p[1] for p in line], "lon": [p[0] for p in line]}, size=15)
    st.caption("وقت میں موجودہ ٹریفک شامل نہیں۔ راستے کی حفاظت کی جانچ نہیں کی گئی۔")

def speak(text):
    try:
        audio = io.BytesIO()
        gTTS(text, lang="ur").write_to_fp(audio)
        st.audio(audio.getvalue(), format="audio/mp3")
    except Exception:
        st.info("آواز ابھی دستیاب نہیں۔")

@st.cache_data(show_spinner=False)
def transcribe(data):
    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    reply = client.models.generate_content(model=MODEL, contents=[
        "The speaker says, in Urdu or Pashto, where they want to go. "
        "Reply with only the place name in English letters, nothing else.",
        types.Part.from_bytes(data=data, mime_type="audio/wav")])
    return reply.text.strip()

def driver_card(lat, lon, full, plat, plon):
    short = "اس مقام" if coords_in(full) else full.split(",")[0].split("،")[0]
    st.subheader("ڈرائیور کو دکھائیں")
    line = f"بھائی، مجھے {short} جانا ہے۔"
    st.markdown(f"## {line}")
    st.markdown(f"## وروره، زه {short} ته ځم.")
    speak(line)
    link = f"https://www.google.com/maps/dir/?api=1&origin={lat},{lon}&destination={plat},{plon}"
    st.link_button("ڈرائیور کو واٹس ایپ کریں",
                   "https://wa.me/?text=" + quote(line + "\n" + link))

@st.cache_data(ttl=600)
def sights(lat, lon):
    area = f"(around:10000,{lat},{lon})"
    q = (f'[out:json][timeout:25];(nwr{area}[tourism~"^(attraction|museum|viewpoint|hotel|guest_house)$"][name];'
         f'nwr{area}[historic][name];);out center 100;')
    r = requests.post("https://overpass-api.de/api/interpreter", data={"data": q},
                      headers={"User-Agent": "MeinKahanHoon-hackathon"}, timeout=40)
    r.raise_for_status()
    out = []
    for e in r.json()["elements"]:
        p, tags = e.get("center", e), e["tags"]
        out.append((metres(lat, lon, p["lat"], p["lon"]), tags.get("name:ur", tags["name"]), p["lat"], p["lon"]))
    return sorted(out)[:25]

def tourist(lat, lon):
    st.subheader("سیاح: قریب کی سیر گاہیں اور ہوٹل")
    if not st.toggle("دکھائیں"):
        return
    try:
        found = sights(round(lat, 4), round(lon, 4))
    except Exception:
        st.warning("فہرست نہیں مل سکی۔ دوبارہ کوشش کریں۔")
        return
    if not found:
        st.info("قریب کوئی جگہ نہیں ملی۔")
        return
    pick = st.selectbox("جگہ منتخب کریں", found, index=None,
                        format_func=lambda p: f"{p[1]} ({p[0] / 1000:.1f} km)")
    if pick:
        _, name, plat, plon = pick
        show_route(lat, lon, plat, plon, "sight")
        driver_card(lat, lon, name, plat, plon)

def coords_in(text):
    """Read 'lat, lon' or a full Google Maps link that contains coordinates."""
    for pattern in (r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)",
                    r"(?:@|[?&](?:q|query|destination)=)(-?\d+\.\d+),\+?(-?\d+\.\d+)",
                    r"^\s*\(?(-?\d+\.\d+)\s*[,،]\s*(-?\d+\.\d+)\)?\s*$"):
        m = re.search(pattern, text)
        if m:
            a, b = float(m[1]), float(m[2])
            if -90 <= a <= 90 and -180 <= b <= 180:
                return a, b
    return None

@st.cache_data(ttl=86400)
def peshawar_areas():
    q = ('[out:json][timeout:40];nwr(around:25000,34.01,71.54)'
         '[place~"^(suburb|neighbourhood|quarter|village|town|hamlet|locality)$"][name];out center;')
    r = requests.post("https://overpass-api.de/api/interpreter", data={"data": q},
                      headers={"User-Agent": "MeinKahanHoon-hackathon"}, timeout=60)
    r.raise_for_status()
    out = []
    for e in r.json()["elements"]:
        p, tags = e.get("center", e), e["tags"]
        label = " / ".join(dict.fromkeys(filter(None, [tags.get("name:en"), tags.get("name:ur", tags["name"])])))
        out.append((label, p["lat"], p["lon"]))
    return sorted(out)

def area_picker(lat, lon):
    st.subheader("پشاور کے علاقے")
    if not st.toggle("علاقوں کی فہرست دکھائیں"):
        return
    try:
        areas = peshawar_areas()
    except Exception:
        st.warning("فہرست نہیں مل سکی۔ دوبارہ کوشش کریں۔")
        return
    pick = st.selectbox(f"علاقہ لکھ کر تلاش کریں ({len(areas)})", areas, index=None, format_func=lambda a: a[0])
    if pick:
        name, plat, plon = pick
        show_route(lat, lon, plat, plon, "area")
        driver_card(lat, lon, name.split(" / ")[-1], plat, plon)

def destination(lat, lon):
    st.subheader("آپ کو کہاں جانا ہے؟")
    name = st.text_input("جگہ کا نام، یا گوگل میپس کے کوآرڈینیٹس لکھیں", placeholder="Saddar Peshawar / 34.0000, 71.5000")
    voice = st.audio_input("یا مائیک دبا کر جگہ کا نام بولیں")
    if voice:
        try:
            name = transcribe(voice.getvalue())
            st.markdown(f"آپ نے کہا: {name}")
        except Exception as e:
            st.warning("آواز سمجھ نہیں آئی۔ دوبارہ بولیں یا لکھیں۔")
            st.code(f"{type(e).__name__}: {str(e)[:200]}")
    if not name:
        return
    try:
        point = coords_in(name)
        if point:
            found = [(metres(lat, lon, *point), f"{point[0]:.5f}, {point[1]:.5f}", *point)]
        else:
            found = find_place(name, round(lat, 4), round(lon, 4))
    except Exception:
        found = None
    if not found:
        st.warning("یہ جگہ ہمارے نقشے میں نہیں ملی۔ گوگل میپس میں کھولیں:")
        st.link_button("🧭 گوگل میپس سے راستہ",
                       "https://www.google.com/maps/dir/?api=1&travelmode=driving&destination=" + quote(name))
        return
    d, full, plat, plon = st.selectbox("صحیح جگہ منتخب کریں", found,
                                       format_func=lambda p: f"{p[1]} ({p[0] / 1000:.0f} km)")
    st.markdown(f"**{full}**")
    st.code(f"{float(plat):.5f}, {float(plon):.5f}")
    st.markdown(f"سیدھا فاصلہ: تقریباً {d / 1000:.1f} کلومیٹر")
    show_route(lat, lon, plat, plon, auto=bool(voice))
    driver_card(lat, lon, full, plat, plon)
    st.link_button("لائیو ٹریفک والا راستہ دیکھیں",
                   f"https://www.google.com/maps/dir/?api=1&origin={lat},{lon}&destination={plat},{plon}")

def describe(places, pashto=False):
    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    prompt = ("سادہ اردو میں دو تین جملوں میں بتائیں کہ یہ شخص کن نشانیوں کے قریب ہے۔ "
              "صرف دی گئی جگہیں اور فاصلے استعمال کریں، راستہ یا سمت خود سے نہ بنائیں۔ "
              f"(distance in metres, name, type): {places}")
    return client.models.generate_content(model=MODEL, contents=prompt + (" Write the answer in Pashto, not Urdu." if pashto else "")).text

@st.cache_data(show_spinner=False)
def answer(data, context):
    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    reply = client.models.generate_content(model=MODEL, contents=[
        "You are a travel helper. Answer the spoken question in Urdu, or in Pashto if the question is in Pashto, in Arabic script. "
        "Never use Hindi or Devanagari script; spoken Hindustani counts as Urdu. "
        "in at most 3 short sentences. Use only these facts about the user's surroundings; "
        "if they are not enough, say you do not know. Never invent places, prices or directions. " + context,
        types.Part.from_bytes(data=data, mime_type="audio/wav")])
    return reply.text.strip()

def assistant(context):
    st.subheader("مجھ سے پوچھیں / له ما وپوښتئ")
    question = st.audio_input("مائیک دبا کر سوال پوچھیں", key="ask")
    if not question:
        return
    try:
        with st.spinner("..."):
            reply = answer(question.getvalue(), context)
    except Exception as e:
        st.code(f"{type(e).__name__}: {str(e)[:200]}")
        return
    st.markdown(reply)
    try:
        st.audio(google_voice(reply), format="audio/wav", autoplay=True)
    except Exception:
        speak(reply)

def main():
    st.set_page_config(page_title="میں کہاں ہوں", page_icon="📍")
    st.markdown("<style>.stMarkdown,h1,h3{direction:rtl;text-align:right}</style>", unsafe_allow_html=True)
    st.title("میں کہاں ہوں؟")
    if not st.toggle("📍 میری لوکیشن تلاش کریں"):
        return
    loc = get_geolocation()
    if not loc or "coords" not in loc:
        st.info("لوکیشن کی اجازت دیں اور چند سیکنڈ انتظار کریں۔")
        return
    lat, lon = loc["coords"]["latitude"], loc["coords"]["longitude"]
    st.map({"lat": [lat], "lon": [lon]}, zoom=15)
    link = f"https://maps.google.com/?q={lat},{lon}"
    st.link_button("واٹس ایپ پر بھیجیں", "https://wa.me/?text=" + quote("میں یہاں ہوں: " + link))
    try:
        around = nearby(round(lat, 5), round(lon, 5))
    except Exception:
        around = []
    assistant(f"Coordinates: {lat:.4f},{lon:.4f}. Nearby (metres, name, type): {around}")
    destination(lat, lon)
    tourist(lat, lon)
    area_picker(lat, lon)
    try:
        places = nearby(round(lat, 5), round(lon, 5))
    except Exception:
        st.warning("قریبی جگہیں نہیں مل سکیں۔ دوبارہ کوشش کریں۔")
        return
    if not places:
        st.info("قریب کوئی نشانی نہیں ملی۔")
        return
    st.subheader("قریبی جگہیں")
    for d, name, kind in places:
        st.markdown(f"**{name}**، {d} میٹر ({kind})")
    try:
        pashto = st.toggle("پښتو")
        text = describe(places, pashto)
        st.markdown(text)
        if pashto:
            return
        audio = io.BytesIO()
        gTTS(text, lang="ur").write_to_fp(audio)
        st.audio(audio.getvalue(), format="audio/mp3")
    except Exception:
        st.info("آواز والی وضاحت ابھی دستیاب نہیں۔")

if __name__ == "__main__":
    main()
