// Lay out the largest holdings first. Fill a strip along the short edge until
// adding the next stock would make the worst rectangle less square.
function tileRects(stocks, width, height){
  const unit = width * height / stocks.reduce((sum, s) => sum + s.weight, 0);
  const areas = stocks.map(s => s.weight * unit), boxes = [];
  let x = 0, y = 0, i = 0;
  while(i < areas.length){
    const horizontal = width < height, side = Math.min(width, height);
    let end = i, total = 0, worst = Infinity;
    while(end < areas.length){
      const sum = total + areas[end], depth = sum / side;
      const ratio = Math.max(areas[i] / depth ** 2, depth ** 2 / areas[end]);
      if(ratio > worst) break;
      worst = ratio; total = sum; end++;
    }
    const depth = total / side;
    let pos = 0;
    for(; i < end; i++){
      const length = areas[i] / depth;
      boxes.push(horizontal ? [x + pos, y, length, depth] : [x, y + pos, depth, length]);
      pos += length;
    }
    if(horizontal){ y += depth; height -= depth; }
    else{ x += depth; width -= depth; }
  }
  return boxes;
}

const sectors = (() => {
  const main = document.querySelector("main"), map = $("treemap"), list = $("holdingRows");
  const picker = $("fundSelect"), fund = $("fundQuote");
  const full = {"XLK":"Technology","XLY":"Consumer Discretionary","XLP":"Consumer Staples","XLC":"Communication Services"};
  const colors = ["#9e1c2b","#c33240","#b45459","#4c5058","#328364","#09834e","#056238"];
  const color = p => p == null ? "#26282d" : colors[p <= -3 ? 0 : p <= -2 ? 1 : p < -.25 ? 2 : p < .25 ? 3 : p < 2 ? 4 : p < 3 ? 5 : 6];
  const change = p => p == null ? "—" : sign(p,2) + "%";
  let current = null, returnY = 0, overview = "";

  $("scale").innerHTML = ["−3%","−2%","−1%","0%","+1%","+2%","+3%"].map(
    (v,i) => `<span style="background:${colors[i]}">${v}</span>`).join("");

  function renderOverview(groups, quotes){
    if(current){ updateFund(); return; }
    const focused = document.activeElement?.dataset.fund;
    const html = groups.map(([s,n]) => [s,n,overlay(s,quotes[s])])
      .sort((a,b) => (b[2]?.pct ?? -99) - (a[2]?.pct ?? -99)).map(([s,n,q]) => {
        const a = q ? Math.min(Math.abs(q.pct)/2.5,1)*.65+.2 : .1;
        const c = q && q.pct < 0 ? `rgba(220,40,40,${a})` : `rgba(20,170,80,${a})`;
        return `<button data-fund="${s}" title="Explore ${esc(full[s] || n)} · ${s}" style="background:${c}"><small>${esc(n)}</small>${q ? change(q.pct) : "…"}</button>`;
      }).join("");
    if(overview === html) return;
    $("heat").innerHTML = overview = html;
    if(focused) $("heat").querySelector(`[data-fund="${focused}"]`)?.focus({preventScroll:true});
  }

  function updateFund(){
    const {etf} = current, q = overlay(etf, S.quotes[etf]);
    fund.innerHTML = `${etf} ${q ? `$${fmt(q.last,2)} <span class="${cls(q.pct)}">${change(q.pct)}</span>` : ""} ↗`;
  }

  function highlight(ticker){
    if(!current) return;
    for(const el of main.querySelectorAll("[data-stock]")) el.classList.toggle("selected", el.dataset.stock === ticker);
  }

  function holding(ticker){
    return current?.data?.stocks.find(s => s.symbol === ticker);
  }

  function info(s){
    return `${s.symbol} · ${s.name} · ${s.price == null ? "No quote" : "$"+fmt(s.price,2)+"  "+change(s.pct)} · ${fmt(s.weight,2)}% of ${current.etf}`;
  }
  function inspect(ticker){
    if(!current?.data) return;
    const s = current.data.stocks.find(s => s.symbol === ticker);
    $("stockInfo").textContent = s ? info(s) : "Size = ETF weight  ·  Color = day change  ·  Select a stock to chart";
    map.querySelector(".inspect")?.classList.remove("inspect");
    if(s) map.querySelector(`[data-stock="${s.symbol}"]`)?.classList.add("inspect");
  }

  function draw(){
    if(!current?.data || !map.clientWidth || !map.clientHeight) return;
    const stocks = current.data.stocks, boxes = tileRects(stocks, map.clientWidth, map.clientHeight);
    const focused = document.activeElement?.dataset.stock;
    const buttons = stocks.map((s,i) => {
      const [x,y,w,h] = boxes[i], btn = document.createElement("button");
      const width = Math.round(x+w) - Math.round(x), height = Math.round(y+h) - Math.round(y);
      const withLogo = width >= 74 && height >= 82;
      const logo = Math.min(60, Math.floor(Math.min(height * .34, width * .42)));
      const showPct = width >= 44 && height >= 29;
      const minChars = showPct ? (Math.abs(s.pct) >= 10 ? 4.6 : 4) : 1;
      const font = Math.floor(Math.min(26, (width-4) / Math.max(minChars, s.symbol.length*.84),
        withLogo ? (height - logo - 6)/2.8 : height/(showPct ? 2.6 : 1.4)));
      btn.className = "tile";
      btn.dataset.stock = s.symbol;
      btn.setAttribute("aria-label", info(s));
      btn.style.cssText = `left:${Math.round(x)}px;top:${Math.round(y)}px;width:${width}px;height:${height}px;background:${color(s.pct)};font-size:${font}px`;
      if(withLogo){
        const img = new Image(logo,logo);
        img.alt = ""; img.referrerPolicy = "no-referrer";
        img.onerror = () => img.remove();
        img.src = `https://logoapi.sh/ticker/${s.symbol}.svg`;
        btn.append(img);
      }
      if(font >= 9) btn.insertAdjacentHTML("beforeend", `<b>${esc(s.symbol)}</b>${showPct ? "<span>"+change(s.pct)+"</span>" : ""}`);
      return btn;
    });
    map.replaceChildren(...buttons);
    highlight(symbol);
    if(focused) map.querySelector(`[data-stock="${focused}"]`)?.focus({preventScroll:true});
  }
  new ResizeObserver(draw).observe(map);

  function display(data){
    const {stocks} = data, quoted = stocks.filter(s => s.pct != null);
    const up = quoted.filter(s => s.pct > 0).length, down = quoted.filter(s => s.pct < 0).length;
    $("breadth").innerHTML = `<span class="up">▲ ${up} up</span> · <span class="down">▼ ${down} down</span> · ${quoted.length-up-down} flat` +
      (quoted.length < stocks.length ? ` · ${stocks.length-quoted.length} unavailable` : "");
    $("mapDate").textContent = (data.stale ? "Cached · " : "") + (data.date ? "Session "+data.date : "Quotes unavailable");
    $("holdingCount").textContent = `${data.etf} · ${stocks.length} holdings`;
    $("weightDate").textContent = data.holdingsDate;
    list.innerHTML = stocks.map(s => `<tr data-stock="${s.symbol}"><td><button>${esc(s.symbol)}</button></td><td title="${esc(s.name)}">${esc(s.name)}</td><td>${fmt(s.weight,2)}%</td><td>${fmt(s.price,2)}</td><td class="${cls(s.pct)}">${change(s.pct)}</td></tr>`).join("");
    draw(); inspect();
  }

  async function refresh(){
    const view = current;
    if(!view || view.busy) return;
    view.busy = true;
    try{
      const data = await api("/api/sector/" + view.etf);
      if(view !== current) return;
      if(JSON.stringify(view.data) === JSON.stringify(data) && !view.failed) return;
      view.failed = false;
      view.data = data;
      display(data);
    }catch{
      if(view !== current) return;
      view.failed = true;
      if(view.data) $("mapDate").textContent = "Refresh failed · showing previous data";
      else map.innerHTML = '<div id="mapMessage">Holdings unavailable <button id="retryMap">Retry</button></div>';
    }finally{ view.busy = false; }
  }

  function open(etf){
    if(!current) returnY = window.scrollY;
    current = {etf};
    picker.innerHTML = S.groups.sectors.map(([s,n])=>`<option value="${s}">${esc(full[s] || n)}</option>`).join("");
    picker.value = etf;
    $("sectorView").hidden = $("holdingList").hidden = false;
    main.classList.add("drill");
    map.innerHTML = '<div id="mapMessage">Loading holdings…</div>';
    for(const id of ["stockInfo","mapDate","weightDate","breadth","holdingRows"]) $(id).replaceChildren();
    $("holdingCount").textContent = etf + " holdings";
    updateFund(); select(etf); refresh();
    window.scrollTo(0,0);
  }

  function close(){
    if(!current) return;
    const etf = current.etf;
    current = null;
    main.classList.remove("drill");
    $("sectorView").hidden = $("holdingList").hidden = true;
    renderOverview(S.groups.sectors,S.quotes);
    $("heat").querySelector(`[data-fund="${etf}"]`)?.focus({preventScroll:true});
    window.scrollTo(0,returnY);
  }

  $("heat").addEventListener("click", e => {
    const btn = e.target.closest("[data-fund]");
    if(btn){ open(btn.dataset.fund); $("allSectors").focus({preventScroll:true}); }
  });
  $("allSectors").onclick = close;
  picker.onchange = () => open(picker.value);
  fund.onclick = () => select(current.etf);
  for(const el of [map,list]){
    el.addEventListener("click", e => {
      if(e.target.id === "retryMap"){ refresh(); return; }
      const button = e.target.closest("[data-stock]");
      if(!button) return;
      select(button.dataset.stock);
      if(matchMedia("(max-width:900px)").matches) $("s-chart").scrollIntoView({block:"nearest"});
    });
    for(const event of ["pointerover","focusin"]) el.addEventListener(event, e => inspect(e.target.closest("[data-stock]")?.dataset.stock));
    for(const event of ["pointerleave","focusout"]) el.addEventListener(event, () => inspect());
  }
  return {renderOverview, refresh, highlight, holding, close};
})();
