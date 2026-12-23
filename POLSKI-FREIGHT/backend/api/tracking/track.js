import { LngLatBounds, Map, Marker, NavigationControl, setWorkerUrl } from "./vendor/maplibre-gl.mjs";

const TEXT = {
  pl: {
    title: "Śledzenie przesyłki | POLSKI FREIGHT",
    label: "Numer przesyłki",
    submit: "Śledź",
    not_found: "Nie znaleziono przesyłki o tym numerze. Sprawdź numer w wiadomości od nadawcy.",
    too_many: "Zbyt wiele zapytań. Spróbuj ponownie za minutę.",
    failed: "Nie udało się pobrać danych. Sprawdź połączenie i spróbuj ponownie.",
    expected: "Przewidywana dostawa: {at}",
    delivered_at: "Dostarczono: {at}",
    approximate: "Pozycja pojazdu jest przybliżona (około 10 km), stan na {at}.",
    no_position: "Przewoźnik nie udostępnia obecnie pozycji pojazdu.",
    simulated: "Dane demonstracyjne: przesyłka i pozycja pojazdu są symulowane.",
    map: "Mapa trasy przesyłki",
    statuses: {
      contract_accepted: "Zlecenie przyjęte", awaiting_collection: "Oczekuje na odbiór", collected: "Odebrano", in_transit: "W transporcie",
      at_border: "Na granicy", at_destination: "W miejscu dostawy", delivered: "Dostarczono", awaiting_documentation: "Dostarczono, oczekuje na dokumenty",
      completed: "Zakończono", cancelled: "Anulowano",
    },
  },
  en: {
    title: "Shipment tracking | POLSKI FREIGHT",
    label: "Shipment reference",
    submit: "Track",
    not_found: "No shipment has this reference. Check the number in the sender's message.",
    too_many: "Too many requests. Try again in a minute.",
    failed: "The data could not be loaded. Check your connection and try again.",
    expected: "Estimated delivery: {at}",
    delivered_at: "Delivered: {at}",
    approximate: "The vehicle's position is approximate (about 10 km), as of {at}.",
    no_position: "The carrier is not sharing the vehicle's position at the moment.",
    simulated: "Demonstration data: the shipment and the vehicle's position are simulated.",
    map: "Map of the shipment's route",
    statuses: {
      contract_accepted: "Order accepted", awaiting_collection: "Awaiting collection", collected: "Collected", in_transit: "In transit",
      at_border: "At the border", at_destination: "At the destination", delivered: "Delivered", awaiting_documentation: "Delivered, awaiting documents",
      completed: "Completed", cancelled: "Cancelled",
    },
  },
};
const REFRESH_MS = 60_000;
const $ = (id) => document.getElementById(id);

let lang = localStorage.getItem("pf-lang") ?? (navigator.language.startsWith("en") ? "en" : "pl");
let shown = null;
let problem = null;
let timer;

const t = (key, values = {}) => TEXT[lang][key].replace(/\{(\w+)\}/g, (_, name) => values[name]);
const moment = (iso) => new Intl.DateTimeFormat(lang === "pl" ? "pl-PL" : "en-GB", { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));

function render() {
  document.documentElement.lang = lang;
  document.title = t("title");
  $("map").setAttribute("aria-label", t("map"));
  for (const node of document.querySelectorAll("[data-text]")) node.textContent = t(node.dataset.text);
  for (const button of document.querySelectorAll("[data-lang]")) button.setAttribute("aria-pressed", String(button.dataset.lang === lang));
  $("message").hidden = !problem;
  $("message").textContent = problem ? t(problem) : "";
  $("result").hidden = !shown;
  if (!shown) return;
  const s = shown;
  $("shown-reference").textContent = s.reference;
  $("status").textContent = TEXT[lang].statuses[s.status] ?? s.status;
  $("arrival").textContent = s.delivered_at ? t("delivered_at", { at: moment(s.delivered_at) })
    : s.status === "cancelled" ? "" : t("expected", { at: moment(s.eta ?? s.scheduled_delivery) });
  $("from").textContent = s.origin;
  $("to").textContent = s.destination;
  $("done").style.width = `${Math.round((s.progress ?? 0) * 100)}%`;
  $("milestones").replaceChildren(...s.milestones.map((m) => {
    const item = document.createElement("li"), at = document.createElement("time");
    at.dateTime = m.at;
    at.textContent = moment(m.at);
    item.append(TEXT[lang].statuses[m.status] ?? m.status, at);
    return item;
  }));
  const moving = !s.delivered_at && s.status !== "cancelled";
  $("precision").textContent = s.position ? t("approximate", { at: moment(s.position.recorded_at) }) : moving ? t("no_position") : "";
  $("simulated").hidden = !s.contains_simulated_data;
}

setWorkerUrl(new URL("./vendor/maplibre-gl-worker.mjs", import.meta.url).href);
const config = await fetch("track/config.json").then((r) => r.json()).catch(() => ({ tiles: "" }));
const map = new Map({
  container: "map",
  center: [17, 52],
  zoom: 4.2,
  attributionControl: { compact: false },
  style: {
    version: 8,
    sources: {
      land: { type: "geojson", data: new URL("./europe.geojson", import.meta.url).href, attribution: "Natural Earth" },
      ...(config.tiles && { tiles: { type: "raster", tiles: [config.tiles], tileSize: 256, attribution: config.attribution } }),
      lane: { type: "geojson", data: { type: "FeatureCollection", features: [] } },
    },
    layers: [
      { id: "sea", type: "background", paint: { "background-color": "#dfe6ec" } },
      { id: "land", type: "fill", source: "land", paint: { "fill-color": ["match", ["get", "code"], "PL", "#ffffff", "#f3f5f7"] } },
      { id: "borders", type: "line", source: "land", paint: { "line-color": "#a9b5c1", "line-width": ["match", ["get", "code"], "PL", 1.6, 0.8] } },
      ...(config.tiles ? [{ id: "tiles", type: "raster", source: "tiles", paint: { "raster-saturation": -0.7 } }] : []),
      // The straight dashed line joins the two ends; it does not claim to be the road taken.
      { id: "lane", type: "line", source: "lane", paint: { "line-color": "#0f2238", "line-width": 2, "line-dasharray": [2, 2] } },
    ],
  },
});
map.addControl(new NavigationControl({ showCompass: false }));
const ready = new Promise((resolve) => map.once("load", resolve));
let markers = [];

async function draw() {
  await ready;
  for (const marker of markers) marker.remove();
  markers = [];
  const ends = shown ? [shown.origin_point, shown.destination_point].map(([lat, lon]) => [lon, lat]) : [];
  map.getSource("lane").setData({ type: "FeatureCollection", features: ends.length
    ? [{ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: ends } }] : [] });
  if (!ends.length) return;
  const put = (className, at) => {
    const element = document.createElement("div");
    element.className = className;
    markers.push(new Marker({ element }).setLngLat(at).addTo(map));
  };
  put("pin", ends[0]);
  put("pin goal", ends[1]);
  if (shown.position) put("truck", [shown.position.lon, shown.position.lat]);
}

function frame() {
  const [a, b] = [shown.origin_point, shown.destination_point];
  const bounds = new LngLatBounds([a[1], a[0]], [a[1], a[0]]).extend([b[1], b[0]]);
  map.fitBounds(bounds, { padding: 70, maxZoom: 8, animate: !matchMedia("(prefers-reduced-motion: reduce)").matches });
}

async function load(reference, first) {
  clearTimeout(timer);
  try {
    const response = await fetch(`api/v1/public/track/${encodeURIComponent(reference)}`, { headers: { "Accept-Language": lang } });
    if (!response.ok) throw response.status === 404 ? "not_found" : response.status === 429 ? "too_many" : "failed";
    shown = await response.json();
    problem = null;
  } catch (reason) {
    problem = typeof reason === "string" ? reason : "failed";
    // A failed refresh keeps the last known state on screen.
    if (first) shown = null;
  }
  render();
  await draw();
  if (first && shown) frame();
  if (shown && !shown.delivered_at && shown.status !== "cancelled") timer = setTimeout(load, REFRESH_MS, reference, false);
}

// The reference lives in the fragment, which browsers never send to a server.
const fromAddress = () => decodeURIComponent(location.hash.slice(1)).trim().toUpperCase();
function open() {
  const reference = fromAddress();
  $("reference").value = reference;
  if (reference) load(reference, true);
}
$("search").addEventListener("submit", (event) => {
  event.preventDefault();
  const reference = $("reference").value.trim().toUpperCase();
  if (reference === fromAddress()) open();
  else location.hash = reference;
});
for (const button of document.querySelectorAll("[data-lang]")) {
  button.addEventListener("click", () => {
    lang = button.dataset.lang;
    localStorage.setItem("pf-lang", lang);
    render();
    if (shown) load(shown.reference, false); // place names come from the server in the chosen language
  });
}
addEventListener("hashchange", open);
render();
open();
