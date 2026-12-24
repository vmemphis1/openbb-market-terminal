// All weights below use the server's priced, non-cash holdings denominator.
const exposureView = (() => {
  const root = document.getElementById("exposure");
  let tab = "companies", limit = 50, filter = "", fund = "";
  const percent = w => w == null ? "—" : w > 0 && w < .01 ? "<0.01%" : fmt(w,2) + "%";
  const meter = w => `<div class="ex-meter"><i style="width:${Math.min(100,w || 0)}%"></i>${percent(w)}</div>`;
  const value = w => w == null ? "—" : fmt(P.totals.value * w / 100,2);
  const tabs = {companies:"Companies",overlap:"Overlap",sector:"Sectors",country:"Countries",sources:"Coverage"};
  const table = (head,rows) => `<table><thead><tr>${head.map(x=>`<th>${x}</th>`).join("")}</tr></thead>
    <tbody>${rows.join("")}</tbody></table>`;

  function sources(data){
    const rows = [];
    function line(s,child){
      const label = child ? "↳ " + esc(s.name) : esc(s.symbol);
      const title = !child && s.covered && s.provider !== "Direct equity"
        ? `<button data-fund="${label}">${label}</button>` : label;
      const detail = s.issue ? `<span class="ex-warn">${esc(s.issue)}</span>`
        : `${esc(s.provider)} ${day(s.date)}`;
      rows.push(`<tr><td>${title}</td><td data-label="Held">${percent(s.weight)}</td><td data-label="Identified">${percent(s.weight == null ? null : s.covered)}</td><td>${detail}</td></tr>`);
    }
    for(const s of data.sources){
      line(s,false);
      for(const child of s.children) line(child,true);
    }
    const refs = data.references.map(r=>esc(r.symbol)+" "+(day(r.date)||"unavailable"));
    return `<p>Choose a fund to see its holdings. Indented rows are already included in the parent.</p>` +
      table(["Position","Held","Identified","Report or gap"],rows) +
      (refs.length ? `<p>Additional classification sources · ${refs.join(" · ")}</p>` : "") +
      `<p>Monthly Vanguard reports accepted up to 62 days old. Other reports expire after 7 days. Unidentified assets can include bonds, cash, derivatives and unmatched securities. Reported weights can exceed 100% slightly.</p>`;
  }

  function breakdown(data){
    const groups = Object.entries(data.groups[tab]).sort((a,b)=>b[1]-a[1]);
    const known = groups.reduce((acc,[,w])=>acc+w,0);
    const rows = groups.map(([label,w])=>`<tr><td>${esc(label)}</td><td data-label="Weight">${meter(w)}</td><td data-label="${esc(P.base)}">${value(w)}</td></tr>`);
    if(known < 100) rows.push(`<tr><td>Unclassified or uncovered</td><td data-label="Weight">${meter(100-known)}</td><td data-label="${esc(P.base)}">${value(100-known)}</td></tr>`);
    return `<p>${tab === "sector" ? "Issuer industries grouped into broad sectors." : "Country reflects the issuer classification. Revenue and currency exposure may differ."} Matched listings can supply missing classifications.</p>` +
      table([tabs[tab],"Weight",esc(P.base)],rows);
  }

  function companies(data){
    const overlap = tab === "overlap";
    const results = data.positions.filter(r => (!overlap || Object.keys(r.via).length > 1)
      && (!fund || r.via[fund]) && (!filter || [r.symbol,r.name,r.country,r.sector,...Object.keys(r.via)]
        .join(" ").toLowerCase().includes(filter)));
    const fundWeight = data.sources.find(s=>s.symbol===fund)?.weight;
    if(fund) results.sort((a,b)=>b.via[fund]-a.via[fund]);
    if(!results.length) return "<p>No matching positions.</p>";
    const rows = results.slice(0,limit).map(r=>{
      const via = Object.entries(r.via).sort((a,b)=>b[1]-a[1])
        .map(([s,w])=>`<span>${esc(s)} ${percent(w)}</span>`).join(" · ");
      const w = fund ? r.via[fund] : r.weight;
      return `<tr><td>${esc(r.symbol)}<small>${esc(r.name)}</small></td>
        <td data-label="${fund ? "Via ETF" : "Weight"}">${meter(w)}</td><td data-label="${esc(P.base)}">${value(w)}</td><td data-label="${fund ? "Of fund" : "Via"}">${fund ? percent(w*100/fundWeight) : via}</td></tr>`;
    });
    return table(["Security",fund ? "Via ETF" : "Weight",esc(P.base),fund ? "Of fund" : "Contributions"],rows)
      + (results.length>limit ? `<p><button data-more>Show more</button> ${limit} of ${results.length}</p>` : "");
  }

  function draw(){
    const data = P.exposure;
    if(!data) return;
    if(fund && !data.sources.some(s=>s.symbol===fund && s.covered)) fund = "";
    const stocks = ["companies","overlap"].includes(tab);
    $("ex-search").hidden = !stocks;
    $("ex-filter").hidden = !fund;
    $("ex-filter").textContent = fund + " ×";
    $("ex-tabs").innerHTML = Object.entries(tabs).map(([k,label])=>
      `<button data-ex="${k}" aria-pressed="${k===tab}">${label}</button>`).join("");
    $("ex-table").innerHTML = stocks ? companies(data) : tab === "sources" ? sources(data) : breakdown(data);
  }

  function render(){
    if(!P?.exposure){
      root.innerHTML = "<p>Loading issuer reports…</p>";
      return;
    }
    if(!P.holdings.length || !P.totals.value){
      root.innerHTML = "<p>Add a priced holding to see exposure.</p><p>Supported ETFs · " + P.funds.map(esc).join(", ") + "</p>";
      return;
    }
    if(!$("ex-table")){
      root.innerHTML = `<div id="ex-summary"></div><div class="ex-tools"><div id="ex-tabs"></div>
        <button id="ex-filter" hidden></button><input type="search" id="ex-search" placeholder="Find a company or fund" aria-label="Filter exposure"></div>
        <div id="ex-table"></div><details><summary>Method and supported ETFs</summary><p>Weights use priced holdings excluding cash.
        A security held through multiple portfolio positions counts once in overlap, at its combined weight.
        Separate listings and share classes may appear separately. Unmatched exchange identifiers stay separate.
        See Coverage for fund dates and missing data.</p><p>${P.funds.map(esc).join(", ")}</p></details>`;
      $("ex-search").value = filter;
      $("ex-search").oninput = e => {filter=e.target.value.trim().toLowerCase(); limit=50; draw();};
    }
    const d = P.exposure, missing = d.sources.filter(s=>s.issue).map(s=>s.symbol);
    const dates = d.sources.flatMap(s=>[s.date,...s.children.map(c=>c.date)]).filter(Boolean).sort();
    const period = dates.length ? day(dates[0]) + (dates[0] === dates.at(-1) ? "" : " – " + day(dates.at(-1))) : "";
    $("ex-summary").innerHTML = `<p>Priced holdings <b>${fmt(P.totals.value,2)} ${esc(P.base)}</b> · Identified <b>${percent(d.covered)}</b> · Held multiple ways <b>${percent(d.overlap)}</b></p>
      ${period ? `<p>Issuer reports · ${period} · Cash excluded</p>` : ""}
      ${missing.length ? `<p class="ex-warn">Excluded · ${missing.map(esc).join(", ")}</p>` : ""}
      ${d.covered < 99.995 ? `<p class="ex-warn">${percent(100-d.covered)} unresolved · Check Coverage for report dates and gaps.</p>` : ""}`;
    draw();
  }

  root.addEventListener("click",e=>{
    const b = e.target.closest("button");
    if(!b || !P?.exposure) return;
    if(b.hasAttribute("data-more")){limit+=100; draw(); return;}
    tab = b.dataset.ex || "companies";
    fund = b.dataset.fund || "";
    limit = 50;
    filter = $("ex-search").value = "";
    draw();
    root.parentElement.scrollTop = 0;
  });
  return {render};
})();
