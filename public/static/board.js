// Sort, filter and map the listings rendered by the server. The URL keeps the
// current view (?tri=prix&arr=11...), so a reload or a shared link shows it again.
(() => {
  const form = document.querySelector(".tools");
  const feed = document.querySelector(".feed");
  if (!form || !feed) return;
  document.documentElement.classList.add("js");

  const num = (value) => (value === undefined || value === "" ? null : Number(value));
  const items = [...feed.children].map((li) => {
    const d = li.dataset;
    const price = num(d.price);
    const area = num(d.area);
    return {
      li,
      seen: num(d.seen) || 0,
      price,
      area,
      ppm: price && area ? price / area : null,
      rooms: num(d.rooms),
      arr: num(d.arr),
      furnished: d.furnished || "nc",
      lat: num(d.lat),
      lng: num(d.lng),
      fav: d.fav === "1",
      marker: null,
    };
  });

  // [value, direction]: listings missing the value always go last.
  const SORTS = {
    recent: [(i) => i.seen, -1],
    prix: [(i) => i.price, 1],
    "prix-desc": [(i) => i.price, -1],
    surface: [(i) => i.area, -1],
    m2: [(i) => i.ppm, 1],
    pieces: [(i) => i.rooms, -1],
  };
  const FIELDS = ["tri", "arr", "meuble", "surface", "prix", "favoris"];

  function readForm() {
    const data = new FormData(form);
    return {
      tri: SORTS[data.get("tri")] ? data.get("tri") : "recent",
      arr: num(data.get("arr")),
      meuble: data.get("meuble") || null,
      surface: num(data.get("surface")),
      prix: num(data.get("prix")),
      favoris: data.get("favoris") === "1",
    };
  }

  function keep(item, state) {
    if (state.favoris && !item.fav) return false;
    if (state.arr && item.arr !== state.arr) return false;
    if (state.meuble && item.furnished !== state.meuble) return false;
    // Unknown surface stays visible: better a false hit than a missed flat.
    if (state.surface && item.area !== null && item.area < state.surface) return false;
    if (state.prix && item.price !== null && item.price > state.prix) return false;
    return true;
  }

  function compare(a, b, [value, direction]) {
    const x = value(a);
    const y = value(b);
    if (x === null && y === null) return b.seen - a.seen;
    if (x === null) return 1;
    if (y === null) return -1;
    return (x - y) * direction || b.seen - a.seen;
  }

  const count = form.querySelector("[data-count]");
  const reset = form.querySelector("[data-reset]");
  const total = Number(form.dataset.total);
  let shownArr = null;

  function apply() {
    const state = readForm();
    items.sort((a, b) => compare(a, b, SORTS[state.tri]));
    const visible = [];
    const fragment = document.createDocumentFragment();
    for (const item of items) {
      item.li.hidden = !keep(item, state);
      if (!item.li.hidden) visible.push(item);
      fragment.append(item.li);
    }
    feed.append(fragment);

    const n = visible.length;
    count.textContent = `${n} annonce${n > 1 ? "s" : ""}${n === total ? "" : ` sur ${total}`}`;
    const filtered = state.arr || state.meuble || state.surface || state.prix || state.favoris;
    reset.hidden = !filtered && state.tri === "recent";

    const params = new URLSearchParams();
    for (const name of FIELDS) {
      let value = name === "tri" ? (state.tri === "recent" ? null : state.tri) : state[name];
      if (value === true) value = "1";
      if (value) params.set(name, value);
    }
    const query = params.toString();
    history.replaceState(null, "", query ? `?${query}` : location.pathname);

    drawMap(visible, state.arr);
  }

  // ---- Map --------------------------------------------------------------
  const CENTROIDS = {
    1: [48.8625, 2.3364], 2: [48.8683, 2.3428], 3: [48.863, 2.3601], 4: [48.8543, 2.3576],
    5: [48.8445, 2.3497], 6: [48.8491, 2.3328], 7: [48.8562, 2.3122], 8: [48.8727, 2.3125],
    9: [48.877, 2.3375], 10: [48.8761, 2.3607], 11: [48.8591, 2.38], 12: [48.8405, 2.388],
    13: [48.8283, 2.3623], 14: [48.8292, 2.3266], 15: [48.8401, 2.2928], 16: [48.859, 2.276],
    17: [48.8873, 2.3067], 18: [48.8925, 2.3484], 19: [48.8871, 2.3848], 20: [48.8634, 2.4012],
  };
  const PARIS = [48.858, 2.345];
  const DOT = { radius: 6, weight: 1.5, color: "#fffaf3", fillColor: "#b5441b", fillOpacity: 0.95 };
  const DOT_HOT = { radius: 10, fillColor: "#1b1611" };
  const ZONE = {
    pane: "zone",
    interactive: false,
    color: "#8c2f10",
    weight: 2.5,
    fillColor: "#b5441b",
    fillOpacity: 0.22,
  };

  const mapEl = document.getElementById("map");
  let map = null;
  let bubbles = null;
  let dots = null;
  let zone = null;
  // Arrondissement number -> outline as [lat, lng] points (Paris open data,
  // simplified to ~5 m). Until it loads, hovering only lights the point.
  let outlines = {};
  if (mapEl && window.L) {
    map = L.map(mapEl, { zoomSnap: 0.5 }).setView(PARIS, 12);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
      maxZoom: 19,
    }).addTo(map);
    // Under the points and bubbles, so the lit area never hides them.
    map.createPane("zone").style.zIndex = 350;
    zone = L.layerGroup().addTo(map);
    bubbles = L.layerGroup().addTo(map);
    dots = L.layerGroup().addTo(map);
    fetch(mapEl.dataset.zones)
      .then((response) => (response.ok ? response.json() : {}))
      .then((data) => {
        outlines = data;
      })
      .catch(() => {});
  } else {
    // Leaflet did not load (offline CDN): drop the map, keep the list.
    document.documentElement.classList.add("no-map");
    mapEl?.closest(".map-pane")?.remove();
    form.querySelector("[data-map-toggle]")?.remove();
  }

  const escape = (text) =>
    String(text ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const arrLabel = (n) => `Paris ${n}${n === 1 ? "er" : "e"}`;

  function popupHtml(item) {
    const link = item.li.querySelector("a.open");
    const where = item.li.querySelector(".meta span")?.textContent ?? "";
    const facts = [...item.li.querySelectorAll(".facts span")].map((s) => s.textContent);
    return `<strong>${item.price ? `${item.price} €` : "Prix n.c."}</strong>
      <span class="pop-where">${escape(where)}</span>
      <span class="pop-facts">${escape(facts.join(" · "))}</span>
      <span><a href="${escape(link?.href)}" target="_blank" rel="noopener noreferrer">${escape(link?.textContent)}</a>
      · <a href="#${escape(item.li.id)}" data-goto="${escape(item.li.id)}">Dans la liste</a></span>`;
  }

  function drawMap(visible, arr) {
    if (!map) return;
    const wasHovered = hovered;
    highlight(null);
    bubbles.clearLayers();
    dots.clearLayers();

    const perArr = new Map();
    for (const item of visible) {
      if (item.arr) perArr.set(item.arr, (perArr.get(item.arr) || 0) + 1);
    }
    for (const [n, total] of perArr) {
      const size = Math.round(26 + Math.min(28, Math.sqrt(total) * 4));
      const marker = L.marker(CENTROIDS[n], {
        icon: L.divIcon({
          className: `arr-bubble${n === arr ? " is-active" : ""}`,
          html: `<span>${total}</span>`,
          iconSize: [size, size],
        }),
        keyboard: true,
        title: `${arrLabel(n)} · ${total} annonce${total > 1 ? "s" : ""}`,
      });
      marker.on("click", () => {
        form.elements.arr.value = n === arr ? "" : String(n);
        apply();
      });
      bubbles.addLayer(marker);
    }

    for (const item of items) item.marker = null;
    for (const item of visible) {
      if (item.lat === null || item.lng === null) continue;
      item.marker = L.circleMarker([item.lat, item.lng], DOT).bindPopup(() => popupHtml(item));
      dots.addLayer(item.marker);
    }
    if (wasHovered && !wasHovered.li.hidden) highlight(wasHovered);

    if (arr !== shownArr) {
      shownArr = arr;
      if (arr) map.flyTo(CENTROIDS[arr], 14, { duration: 0.6 });
      else map.flyTo(PARIS, 12, { duration: 0.6 });
    }
  }

  // Hovering a card lights up its arrondissement and, when the site gave
  // one, its point on the map; the bubbles and other points step back.
  let hovered = null;
  function highlight(item) {
    if (item === hovered || !map) return;
    if (hovered?.marker) {
      hovered.marker.setStyle(DOT);
      hovered.marker.getElement()?.classList.remove("is-hot");
    }
    zone.clearLayers();
    hovered = item;
    const outline = item && outlines[item.arr];
    if (outline) zone.addLayer(L.polygon(outline, ZONE));
    if (item?.marker) {
      item.marker.setStyle(DOT_HOT).bringToFront();
      item.marker.getElement()?.classList.add("is-hot");
    }
    mapEl.classList.toggle("is-hovering", Boolean(outline || item?.marker));
  }
  // The gaps between cards keep the last one lit, so moving down the list
  // does not flicker the map.
  feed.addEventListener("mouseover", (event) => {
    const item = items.find((i) => i.li.contains(event.target));
    if (item) highlight(item);
  });
  feed.addEventListener("mouseout", (event) => {
    if (!feed.contains(event.relatedTarget)) highlight(null);
  });

  // "Dans la liste" in a popup scrolls to the card and flashes it.
  mapEl?.addEventListener("click", (event) => {
    const link = event.target.closest("[data-goto]");
    if (!link) return;
    event.preventDefault();
    const li = document.getElementById(link.dataset.goto);
    if (!li) return;
    li.scrollIntoView({ behavior: "smooth", block: "center" });
    li.classList.remove("flash");
    void li.offsetWidth;
    li.classList.add("flash");
  });

  // ---- Favourites -------------------------------------------------------
  // Stored in the database, so a star set on the phone shows on the PC too.
  const favCount = form.querySelector("[data-fav-count]");
  const countFavs = () => {
    favCount.textContent = `(${items.filter((i) => i.fav).length})`;
  };

  function setFav(item, fav) {
    item.fav = fav;
    if (fav) item.li.dataset.fav = "1";
    else delete item.li.dataset.fav;
    item.li.querySelector("[data-fav-toggle]").setAttribute("aria-pressed", String(fav));
    countFavs();
  }

  feed.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-fav-toggle]");
    if (!button || button.disabled) return;
    const item = items.find((i) => i.li.contains(button));
    const fav = !item.fav;
    setFav(item, fav);
    button.disabled = true;
    try {
      const response = await fetch("/favoris", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: item.li.id, favori: fav }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      button.title = fav ? "Retirer des favoris" : "Ajouter aux favoris";
    } catch {
      setFav(item, !fav);
      button.title = "Pas enregistré, réessaie";
    } finally {
      button.disabled = false;
    }
    // Unstarring in the favourites view drops the card from it.
    if (readForm().favoris) apply();
  });

  // ---- Controls ---------------------------------------------------------
  // How many listings each furnished option holds, e.g. "Meublé (212)".
  for (const option of form.elements.meuble.options) {
    if (!option.value) continue;
    const n = items.filter((i) => i.furnished === option.value).length;
    option.textContent += ` (${n})`;
  }
  const params = new URLSearchParams(location.search);
  for (const name of FIELDS) {
    if (!params.has(name)) continue;
    const field = form.elements[name];
    if (field.type === "checkbox") field.checked = params.get(name) === field.value;
    else field.value = params.get(name);
  }
  countFavs();
  form.addEventListener("input", apply);
  form.addEventListener("submit", (event) => event.preventDefault());
  reset.addEventListener("click", () => {
    form.reset();
    apply();
  });

  // Small screens: the map sits above the list and can be folded away.
  const toggle = form.querySelector("[data-map-toggle]");
  const board = document.querySelector(".board");
  if (!toggle) {
    apply();
    return;
  }
  const setMapHidden = (hidden) => {
    board.classList.toggle("map-hidden", hidden);
    toggle.textContent = hidden ? "Afficher la carte" : "Masquer la carte";
    toggle.setAttribute("aria-pressed", String(!hidden));
    if (!hidden) map?.invalidateSize();
    try {
      localStorage.setItem("locatif-map-hidden", hidden ? "1" : "");
    } catch {}
  };
  let startHidden = false;
  try {
    startHidden = localStorage.getItem("locatif-map-hidden") === "1";
  } catch {}
  toggle.addEventListener("click", () => setMapHidden(!board.classList.contains("map-hidden")));
  setMapHidden(startHidden);

  apply();
})();
