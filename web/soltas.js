// Edito Drone — ilusões como posts soltos (dronetools/soltas.py): escolher o tipo, uma das combinações sugeridas, ajustar
// vendo como fica e exportar. A amostra vem do servidor (os quadros da triagem, com a cor da tela); a prévia em movimento e
// o vídeo final são tarefas.
// Usa de app.js: $, $$, E, api, arq, enc, esc, aviso, abrir, vazio, rodar, fmtS, curto, miniatura, guardado, guardar, infoFmt,
// opcoesCor; de ilusoes.js: IL_TIPOS, ilControles.

const IS = { pasta: null, tipo: "ceu", d: null, ped: null, r: null, k: 0, pedido: 0, carga: 0, t: 0, previa: null };
const isCena = id => E.voo?.triagem?.cenas.find(c => c.id === id);
const isUrl = (ped, extra = {}) => `/api/ilusoes/amostra?${new URLSearchParams({ pasta: E.pasta, pedido: JSON.stringify(ped), ...opcoesCor(), ...extra })}`;
const isAsp = f => { const i = infoFmt(f); return `${i.largura} / ${i.altura}`; };
const isPadrao = (cenas, tipo = IS.tipo) => ({ tipo, cenas, inicios: [], dur: 6, passagem: 0.5, ajustes: {}, formato: guardado("is-formato", "reels") });

$("#is-ir-montar").onclick = ev => { ev.preventDefault(); $('#passos [data-aba="montar"]').click(); };
$("#is-tipos").innerHTML = Object.entries(IL_TIPOS).map(([k, t]) => `<button data-tipo="${k}"><b>${t.nome}</b><small class="mudo">${t.sobre}</small></button>`).join("");
$$("#is-tipos button").forEach(b => b.onclick = () => { if (IS.tipo !== b.dataset.tipo) { IS.tipo = b.dataset.tipo; IS.ped = null; carregarIlusoes(); } });

async function carregarIlusoes() {
  const box = $("#is-sugestoes"), pasta = E.pasta, tipo = IS.tipo, n = ++IS.carga;
  $$("#is-tipos button").forEach(b => b.classList.toggle("ativo", b.dataset.tipo === tipo));
  if (IS.pasta !== pasta) { IS.ped = null; IS.d = null; }
  if (!E.voo?.triagem) {
    $("#is-editor").hidden = $("#is-titulo-sug").hidden = $("#is-prontas-topo").hidden = true;
    $("#is-prontas").innerHTML = "";
    return vazio(box, "Rode a triagem deste voo primeiro (passo 1).");
  }
  if (!IS.ped) { $("#is-editor").hidden = true; vazio(box, "procurando as cenas que combinam…"); }
  let d;
  try { d = await api(`/api/ilusoes?pasta=${enc(pasta)}&tipo=${tipo}`); }
  catch (e) { if (n === IS.carga) vazio(box, esc(e.message)); return; }
  if (n !== IS.carga) return;
  IS.pasta = pasta; IS.d = d;
  const ha = !!d.combinacoes.length;
  $("#is-titulo-sug").hidden = !ha;
  if (!ha) vazio(box, tipo === "espelho" ? "Nenhuma cena deste voo tem tamanho para isso."
    : "Nenhuma cena deste voo tem céu que chegue: esta ilusão pede a câmera olhando para a frente. O <b>Espelho</b> funciona com qualquer cena.");
  else {
    box.innerHTML = d.combinacoes.map((c, i) => `<button data-i="${i}" title="${c.map(id => esc(`${id} · ${curto(isCena(id)?.arquivo || "")}`)).join(" + ")}">
      <img loading="lazy" alt="" src="${esc(isUrl({ ...isPadrao(c), formato: "reels" }, { parada: 1, lado: 360 }))}">
      <span>${c[0] === c[1] ? `${c[0]} dobrada` : c.join(" + ")}</span></button>`).join("");
    $$("button", box).forEach(b => b.onclick = () => { isAbrir({ ...isPadrao(d.combinacoes[+b.dataset.i]), ajustes: { ...IS.ped?.ajustes }, dur: IS.ped?.dur ?? 6 }); $("#is-editor").scrollIntoView({ block: "nearest", behavior: "smooth" }); });
  }
  isProntas();
  if (!IS.ped && ha) isAbrir(isPadrao(d.combinacoes[0]));
  else if (IS.ped) isMudou();
}

// ------------------------------------------------------------------ o que está aberto
function isAbrir(ped) {
  IS.ped = ped; IS.k = 0; IS.previa = null;
  $("#is-editor").hidden = false;
  $("#is-formato").value = ped.formato;
  isVideo(null);
  isMudou();
}
// confere o pedido no servidor (até onde as cenas aguentam) e mostra como fica. Vários toques seguidos viram um pedido só
function isMudou(espera = 0) {
  clearTimeout(IS.t);
  IS.t = setTimeout(async () => {
    const n = ++IS.pedido, ped = IS.ped;
    if (!ped) return;
    try {
      const r = await api(`/api/ilusoes/pedido?pasta=${enc(E.pasta)}&pedido=${enc(JSON.stringify(ped))}`);
      if (n !== IS.pedido) return;
      IS.r = r;
      isMostrar();
    } catch (e) {
      if (n !== IS.pedido) return;
      $("#is-info").innerHTML = `<span class="alerta">${esc(e.message)}</span>`;
      $("#bt-is-exportar").disabled = $("#bt-is-previa").disabled = true;
    }
  }, espera);
}
const isMexeu = (m, espera = 150) => { Object.assign(IS.ped, m); isVideo(null); isMudou(espera); };

function isMostrar() {
  const { pedido: p, maximo, sobra } = IS.r, t = IL_TIPOS[p.tipo], rodando = !!$("#tarefa:not(.oculto):not(.ok):not(.falhou)");
  $("#bt-is-exportar").disabled = $("#bt-is-previa").disabled = rodando;
  $("#is-editor").style.setProperty("--asp", isAsp(p.formato));
  const img = $("#is-amostra"), url = isUrl(p);
  if (img.dataset.url !== url) {
    img.dataset.url = url; img.classList.add("carregando");
    const nova = new Image();          // a antiga fica até a nova chegar
    nova.onload = () => { if (img.dataset.url === url) { img.src = url; img.classList.remove("carregando"); } };
    nova.onerror = () => { if (img.dataset.url === url) { img.classList.remove("carregando"); $("#is-ver-nota").textContent = "não consegui montar a amostra"; } };
    nova.src = url;
  }
  $("#is-ver-nota").textContent = !$("#is-video").hidden ? "prévia rápida, em 540p" : p.tipo === "ceu" || p.tipo === "espelho" ? "amostra com um quadro de cada take"
    : "amostra do movimento, sobre um quadro parado de cada take";
  $("#is-takes").innerHTML = p.cenas.map((id, k) => {
    const c = isCena(id) || {}, meio = (c.inicio || 0) + p.inicios[k] + 1, im = c.arquivo ? miniatura(c.arquivo, meio) : "";
    return `<div class="is-take"><div class="img"${im ? ` style="background-image:url('${im}')"` : ""}><span class="cena">${id}</span></div>
      <div><div class="topo"><span>${t.lados[k] ? `<b>${t.lados[k][0].toUpperCase() + t.lados[k].slice(1)}</b> · ` : ""}<span class="mudo">${esc(curto(c.arquivo || ""))}${c.manobra ? ` · ${esc(c.manobra)}` : ""}</span></span>
        <button class="sec mini" data-trocar="${k}">Trocar cena</button></div>
        ${sobra[k] < 0.1 ? '<small class="mudo">usa a cena inteira</small>' : `<label class="mudo" title="onde o trecho começa, dentro da cena">Começa em <output>${fmtS(p.inicios[k])}</output> de ${fmtS(c.duracao || 0)}
          <input type="range" data-ini="${k}" min="0" max="${sobra[k]}" step="0.1" value="${p.inicios[k]}"></label>`}</div></div>`;
  }).join("") + (t.takes > 1 ? '<div><button class="sec mini" data-inverter title="os dois mundos trocam de lugar">⇅ Trocar os dois de lugar</button></div>' : "");
  $$("[data-ini]", $("#is-takes")).forEach(el => {
    el.oninput = () => { $("output", el.closest("label")).textContent = fmtS(+el.value); };
    el.onchange = () => { const inicios = [...p.inicios]; inicios[+el.dataset.ini] = +el.value; isMexeu({ inicios }); };
  });
  $$("[data-trocar]", $("#is-takes")).forEach(b => b.onclick = () => { IS.k = +b.dataset.trocar; $("#is-trocar").open = true; isCenas(); $("#is-trocar").scrollIntoView({ block: "nearest", behavior: "smooth" }); });
  const inv = $("[data-inverter]", $("#is-takes"));
  if (inv) inv.onclick = () => isMexeu({ cenas: [...p.cenas].reverse(), inicios: [...p.inicios].reverse() });
  ilControles($("#is-ajustes"), { tipo: p.tipo, ...p.ajustes }, m => isMexeu({ ajustes: { ...IS.ped.ajustes, ...m } }));
  const dur = $("#is-dur");
  dur.max = maximo; dur.value = p.dur; $("#is-dur-v").textContent = fmtS(p.dur);
  $("#l-is-passagem").hidden = p.tipo !== "virada";
  $("#is-passagem").value = p.passagem; $("#is-passagem-v").textContent = fmtS(p.dur * p.passagem);
  $("#is-info").textContent = `${fmtS(p.dur)}, sem som. ` + (IS.ped.dur > maximo ? `As cenas só aguentam ${fmtS(maximo)}. ` : "") + `Cor: ${$("#cor-nome").textContent || "sem look"}.`;
  isMarca();
  $$("#is-sugestoes button").forEach(b => b.classList.toggle("ativo", IS.d?.combinacoes[+b.dataset.i]?.join() === p.cenas.join()));
  if ($("#is-trocar").open) isCenas();
  $("#is-trocar summary").textContent = t.takes > 1 ? `Trocar a cena ${t.lados[IS.k]}` : "Trocar a cena";
}
$("#is-dur").oninput = ev => { $("#is-dur-v").textContent = fmtS(+ev.target.value); };
$("#is-dur").onchange = ev => isMexeu({ dur: +ev.target.value });
$("#is-passagem").oninput = ev => { if (IS.r) $("#is-passagem-v").textContent = fmtS(IS.r.pedido.dur * +ev.target.value); };
$("#is-passagem").onchange = ev => isMexeu({ passagem: +ev.target.value });
$("#is-formato").onchange = ev => { guardar("is-formato", ev.target.value); isMexeu({ formato: ev.target.value }); };
$("#is-marca").onchange = ev => guardar("is-marca", ev.target.checked);
// a marca d'água é a das Configurações: sem uma, não há o que ligar
function isMarca() {
  const cb = $("#is-marca"), tem = !!E.inicio?.marca?.marca;
  cb.disabled = !tem; cb.checked = tem && guardado("is-marca", true);
  $("#l-is-marca").title = tem ? "a das Configurações" : "ainda sem marca nas Configurações";
}
// as cenas que servem, da melhor para a pior: clicar põe no lugar do take escolhido
function isCenas() {
  const box = $("#is-cenas"), p = IS.r?.pedido, t = IL_TIPOS[p.tipo];
  $("#is-trocar summary").textContent = t.takes > 1 ? `Trocar a cena ${t.lados[IS.k]}` : "Trocar a cena";
  box.style.setProperty("--asp", "16 / 9");
  box.innerHTML = (IS.d?.cenas || []).map(id => {
    const c = isCena(id); if (!c) return "";
    return `<button class="tr-cena${p.cenas[IS.k] === id ? " usada" : ""}${c.selecionada ? "" : " fora"}" data-id="${id}"><div class="img" style="background-image:url('${c.miniatura ? arq("_saida/triagem/" + c.miniatura) : ""}')">
      <span class="nota">${(+c.nota).toFixed(1)}</span>${c.estrela ? '<span class="tag">★</span>' : ""}</div>
      <div><b>${id}</b> <span class="mudo">${esc(curto(c.arquivo))} · ${c.duracao.toFixed(1)}s</span></div></button>`;
  }).join("");
  $$("button", box).forEach(b => b.onclick = () => {
    const cenas = [...p.cenas], inicios = [...p.inicios];
    cenas[IS.k] = b.dataset.id; inicios[IS.k] = null;
    isMexeu({ cenas, inicios }, 0);
  });
}
$("#is-trocar").ontoggle = ev => { if (ev.target.open && IS.r) isCenas(); };

// ------------------------------------------------------------------ prévia em movimento e exportação
function isVideo(url) {
  const v = $("#is-video");
  v.hidden = !url; $("#is-amostra").hidden = !!url;
  if (url) { v.src = url; v.play().catch(() => {}); }
  else if (v.src) { v.pause(); v.removeAttribute("src"); v.load(); }
}
const isRodar = (previa, depois) => rodar("ilusao", { ...opcoesCor(), pedido: IS.r.pedido, previa, marca: $("#is-marca").checked }, depois);
$("#bt-is-previa").onclick = async () => {
  if (!IS.r) return;
  await pv("ccGuardar");
  const de = JSON.stringify(IS.r.pedido);
  isRodar(true, async () => {
    const d = await api(`/api/ilusoes?pasta=${enc(E.pasta)}&tipo=${IS.tipo}`);
    if (!d.previa || !IS.r || JSON.stringify(IS.r.pedido) !== de) return;   // você já mudou alguma coisa
    isVideo(arq(d.previa.rel, d.previa.mtime));
    $("#is-ver-nota").textContent = "prévia rápida, em 540p";
  });
};
$("#bt-is-exportar").onclick = async () => {
  if (!IS.r) return;
  await pv("ccGuardar");
  isRodar(false, async () => {
    const d = await api(`/api/ilusoes?pasta=${enc(E.pasta)}&tipo=${IS.tipo}`);
    if (IS.d) IS.d.prontas = d.prontas;
    isProntas();
    aviso("Ilusão pronta: está em Já exportadas, no fim da página.", "info", 5000);
  });
};
$("#bt-is-pasta").onclick = () => abrir("ilusoes");
function isProntas() {
  const l = IS.d?.prontas || [];
  $("#is-prontas-topo").hidden = !l.length;
  $("#is-prontas").innerHTML = l.map(f => `<div class="final"><video src="${arq(f.rel, f.mtime)}" controls preload="metadata" playsinline></video>
    <div class="info"><span><b>${esc(f.nome)}</b><br><span class="mudo">${IL_TIPOS[f.tipo]?.nome || ""} · ${f.cenas[0] === f.cenas[1] ? f.cenas[0] : f.cenas.join(" + ")} · ${fmtS(f.dur)}</span></span>
      <button class="sec mini" data-abrir="${esc(f.rel)}">ver na pasta</button></div></div>`).join("");
  $$("[data-abrir]", $("#is-prontas")).forEach(b => b.onclick = () => abrir(b.dataset.abrir));
}
