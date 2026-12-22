// Edito Drone — editar o storyboard (Etapa 4): o painel do plano selecionado (trecho, batidas, dividir, inserir,
// tirar, legenda), desfazer e refazer, e os atalhos do teclado. Numa cena com 3 takes juntos, o painel mexe num take de
// cada vez: PV.faixa (0 em cima, 1 no meio, 2 embaixo). Numa ilusão com dois takes também: 0 é o do plano e 1, o outro.
// Usa de app.js: $, $$, E, aviso, fmtS, pv, editarPlano, proibirDoPlano, sincronizarCena, miniatura, girada, recortado, aceitaTrios, nomesTrio; de
// previa.js: PV, pvIr, pvIrPlano, pvSelecionar, pvTocar, pvTempo; de enquadrar.js: eqAbrir; de corcena.js: ccPainel, ccGuardar;
// de ilusoes.js: ilPainel, ilNome.

const PASSO_TRECHO = 0.5;
const EP = { pend: null, t: 0, raf: 0, mostrar: null, fila: Promise.resolve() };
const nn = n => String(n).padStart(2, "0");
const planoN = n => E.sb?.plano?.planos.find(p => p.n === n);
// o plano em que os atalhos mexem: o selecionado ou o que está na prévia
const planoAlvo = () => planoN(PV.sel) || planoN(PV.d?.pecas[Math.max(0, PV.k)]?.n);

const FAIXAS = ["de cima", "do meio", "de baixo"];
// o take em que o painel mexe: o plano ou, com 3 takes juntos, o da faixa escolhida (com `faixa` para mandar ao servidor)
const takeDe = (pl, k = PV.faixa) => !pl?.faixas ? pl
  : pl.ilusao ? (k ? { ...pl, giro: 0, trecho_manual: false, ...pl.faixas[0], faixa: 1 } : { ...pl, faixa: 0 })
  : k === 1 ? { ...pl, faixa: 1 }
  : { ...pl, giro: 0, trecho_manual: false, ...pl.faixas[k ? 1 : 0], faixa: k };
const vistoDe = q => { const v = E.sb?.visual?.[q.n - 1] || {}; return v.faixas?.[q.faixa] || v; };

const ilCenas = pl => [pl.cena, ...(pl.faixas || []).map(f => f.cena)].join(" + ");

// ------------------------------------------------------------------ painel do plano
function edPainel(pl) {
  const box = $("#sb-painel");
  box.hidden = !pl;
  if (!pl) return;
  const q = takeDe(pl), v = vistoDe(q), il = pl.ilusao, trio = !!pl.faixas && !il, bt = acao => $(`[data-acao="${acao}"]`, box);
  $("#pn-titulo").textContent = `Plano ${nn(pl.n)}`;
  $("#pn-info").textContent = `${trio ? nomesTrio(pl) : il ? `${ilNome(il).toLowerCase()}: ${ilCenas(pl)}` : pl.cena} · ${fmtS(pl.dur_saida)} · ${pl.batidas} batida${pl.batidas > 1 ? "s" : ""}`
    + (v.manobra && !trio && !il ? ` · ${v.manobra}` : "") + (pl.travado ? " · travado" : "");
  bt("travar").textContent = pl.travado ? "Destravar" : "Travar";
  bt("menos").disabled = bt("dividir").disabled = bt("inserir").disabled = pl.batidas < 2;
  if (il?.tipo === "virada") bt("dividir").disabled = true;     // quem separa os dois é o "Desfazer" dela
  bt("tirar").disabled = E.sb.plano.planos.length < 2;
  bt("juntar").hidden = trio || !!il || !aceitaTrios(E.formato);
  // num vertical de uma faixa, o Enquadrar escolhe a tira da altura que aparece; no 16:9, para que lado o vertical gira
  bt("enquadrar").hidden = v.sumiu || (il && il.tipo !== "virada") || (!recortado(E.formato) ? q.orientacao !== "vertical"
    : trio ? q.orientacao !== "vertical" : q.orientacao !== "horizontal");
  bt("enquadrar").title = trio ? "que parte da altura deste take vertical aparece na faixa, ou girá-lo 90° para entrar inteiro (vale para a cena, em todos os vídeos)"
    : !recortado(E.formato) ? "para que lado este take vertical gira para entrar inteiro no 16:9 (vale para a cena, em todos os vídeos)"
    : "escolher à mão a parte da imagem que aparece no vídeo em pé, ou girar o take 90° para entrar inteiro (vale para a cena, em todos os vídeos)";
  $("#l-pn-zoom").hidden = trio || !!il;
  edFaixas(pl); ilPainel(pl);
  edZoom(pl); edNivel(q);
  edTrecho(q, v);
  lgPainel(pl, E.sb.visual?.[pl.n - 1] || {});
  ccPainel(q, v);
}
// 3 takes juntos: qual deles o painel mostra, a ordem e a volta a um plano comum
function edFaixas(pl) {
  const box = $("#pn-faixas"), k = PV.faixa;
  box.hidden = !pl.faixas || !!pl.ilusao;
  if (box.hidden) return;
  const tres = $("#pn-tres"), q = takeDe(pl), v = vistoDe(q);
  tres.innerHTML = [0, 1, 2].map(i => {
    const x = takeDe(pl, i), vx = vistoDe(x);
    return `<button data-k="${i}" class="${i === k ? "ativo" : ""}" title="o take ${FAIXAS[i]}${vx.girar ? " (girado 90°)" : ""}" style="${vx.img ? `background-image:url('${girada(arq(vx.img), vx.girar)}')` : ""}${vx.y != null ? `;background-position:50% ${vx.y}%` : ""}"><span>${x.cena}</span>${vx.nunca ? "<em>⛔</em>" : ""}</button>`;
  }).join("");
  $$("button", tres).forEach(b => b.onclick = () => edFaixa(+b.dataset.k));
  $("#pn-faixa-nome").textContent = `o ${FAIXAS[k]}, ${q.cena}${v.manobra ? ` · ${v.manobra}` : ""}${v.sumiu ? " · cena saiu da triagem" : ""}${v.nunca ? " · marcada ⛔" : ""}`;
  $("[data-faixa=sobe]", box).disabled = k === 0;
  $("[data-faixa=desce]", box).disabled = k === 2;
}
function edFaixa(k) {
  if (k === PV.faixa) return;
  edDescarregar();          // o trecho do outro take que ainda não foi guardado
  PV.faixa = k;
  pvSelecionar(PV.sel);
}
$("#pn-faixas").onclick = ev => {
  const b = ev.target.closest("button[data-faixa]"), pl = planoN(PV.sel);
  if (!b || !pl?.faixas) return;
  b.blur();
  const k = PV.faixa, para = b.dataset.faixa === "sobe" ? k - 1 : k + 1;
  edFila(async () => {
    if (b.dataset.faixa === "separar") return editarPlano({ acao: "separar", n: pl.n, faixa: k }, `Plano ${nn(pl.n)}: ficou só a ${takeDe(pl, k).cena}. Ctrl+Z desfaz.`);
    PV.faixa = para;        // o painel continua no mesmo take, no lugar novo
    if (!await editarPlano({ acao: "faixas", n: pl.n, de: k, para })) PV.faixa = k;
  });
};
// zoom lento do plano: automático (só nas cenas quase paradas) ou escolhido por você
function edZoom(pl) {
  const sel = $("#pn-zoom"), z = pl.zoom, pct = z ? `${(Math.abs(z[1] - z[0]) * 100).toFixed(1).replace(".0", "").replace(".", ",")}%` : "";
  const faz = z ? (z[1] > z[0] ? `aproxima ${pct}` : `afasta ${pct}`) : "";
  sel.options[0].text = pl.zoom_modo ? "automático" : `automático (${faz || "sem zoom"})`;
  $("[value=dividido]", sel).hidden = pl.zoom_modo !== "dividido";
  sel.value = pl.zoom_modo || "auto";
  sel.disabled = !!E.sb.visual?.[pl.n - 1]?.sumiu;
}
$("#pn-zoom").onchange = ev => {
  const pl = planoN(PV.sel), modo = ev.target.value;
  ev.target.blur();
  if (pl && modo !== "dividido") edFila(() => editarPlano({ acao: "zoom", n: pl.n, modo }));
};
// nivelar o horizonte: os graus que ele está torto no take. As linhas na prévia ajudam a acertar no olho
const graus = v => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(1).replace(".", ",")}°`;
function edNivel(pl) {
  const el = $("#pn-nivel");
  if (document.activeElement !== el) el.value = pl.giro || 0;
  $("#pn-nivel-medir").disabled = !!vistoDe(pl).sumiu;
}
function edNivelar(n, v, msg, faixa) {
  return edFila(() => {
    if (Math.abs((takeDe(planoN(n), faixa)?.giro || 0) - v) < 0.005) return msg && aviso(msg, "info", 4000);
    return editarPlano({ acao: "nivelar", n, graus: v, faixa }, msg);
  });
}
{
  const el = $("#pn-nivel"), linhas = sim => $("#pv-nivel").hidden = !sim;
  el.onfocus = () => {
    linhas(true);
    if (PV.sel && PV.d?.pecas[PV.k]?.n !== PV.sel) pvIrPlano(PV.sel);
  };
  el.onblur = () => linhas(false);
  el.onchange = () => {
    const pl = takeDe(planoN(PV.sel)), v = Math.max(-5, Math.min(5, +el.value || 0));
    el.value = v;
    if (pl) edNivelar(pl.n, v, null, pl.faixa);
  };
  $("#pn-nivel-medir").onclick = async ev => {
    const b = ev.currentTarget, pl = takeDe(planoN(PV.sel));
    b.blur();
    if (!pl) return;
    b.disabled = true; b.textContent = "medindo…";
    try {
      const r = await api(`/api/plano/horizonte?pasta=${enc(E.pasta)}&formato=${enc(E.formato)}&recorte=${enc(E.recorte || "")}&n=${pl.n}&faixa=${pl.faixa ?? ""}`);
      if (takeDe(planoN(pl.n), pl.faixa)?.cena === pl.cena) await edNivelar(pl.n, r.graus, Math.abs(r.graus) < 0.05 ? "O horizonte deste plano já está reto."
        : `Horizonte torto ${graus(r.graus)}: nivelado. Confira na prévia; Ctrl+Z desfaz.`, pl.faixa);
    } catch (e) { aviso(e.message, "info"); }
    b.disabled = false; b.textContent = "medir";
  };
}
// uma edição por vez, na ordem: três toques rápidos no "+" são três batidas
async function edLivre() { while (ocupado.v) await new Promise(r => setTimeout(r, 25)); }
function edFila(f) {
  EP.fila = EP.fila.then(edLivre).then(f).catch(e => aviso(e.message));
  return EP.fila;
}
const edAcao = acao => edFila(() => edFazer(acao, planoAlvo()));
async function edFazer(acao, pl) {
  if (!pl) return;
  const n = pl.n, faixa = takeDe(pl).faixa;
  switch (acao) {
    case "menos": return pl.batidas > 1 && editarPlano({ acao: "batidas", n, batidas: pl.batidas - 1 });
    case "mais": return editarPlano({ acao: "batidas", n, batidas: pl.batidas + 1 });
    case "travar": return editarPlano({ acao: "travar", n, travado: !pl.travado });
    case "sugerir": return editarPlano({ acao: "sugerir", n, faixa }, r =>
      `Plano ${nn(n)}: ${r.sugerida.saiu} → ${r.sugerida.entrou} (${r.sugerida.motivo}). De novo para outra.`);
    case "tirar": return editarPlano({ acao: "tirar", n }, `Plano ${nn(n)} tirado: o vizinho ocupou o tempo. Ctrl+Z desfaz.`,
      { sel: PV.sel && n });
    case "dividir": return editarPlano({ acao: "dividir", n, em: edCorte(n) },
      "Dividido: a imagem continua igual até você mudar a cena ou o trecho de um dos dois.", { sel: n + 1 });
    case "inserir": return editarPlano({ acao: "inserir", n, em: edCorte(n) }, r =>
      `Entrou a ${r.inserido.cena} no plano ${nn(r.inserido.n)}${r.inserido.motivo ? ` (${r.inserido.motivo})` : ""}. Se quiser outra, escolha na lista.`,
      { sel: n + 1 });
    case "nunca": return proibirDoPlano(takeDe(pl));
    case "juntar": return editarPlano({ acao: "juntar", n }, r => {
      const novo = r.plano.planos[n - 1], ficou = [novo.cena, ...novo.faixas.map(f => f.cena)].includes(pl.cena);
      const vert = [novo, ...novo.faixas].some(f => f.orientacao === "vertical");
      return `Plano ${nn(n)}: ${nomesTrio(novo)} juntos.`
        + (ficou ? "" : ` A ${pl.cena} saiu${pl.orientacao === "vertical" ? ": a imagem dela sobe ou desce depressa demais para uma faixa" : ""}.`)
        + (vert ? " Do take vertical aparece a tira do meio; para escolher outra, clique nele e em Enquadrar…" : "")
        + " Para mudar um deles, clique nele no painel; Ctrl+Z desfaz.";
    });
    case "enquadrar": { const q = takeDe(pl); return eqAbrir(vistoDe(q).cena || q.cena, q.inicio_fonte + q.dur_fonte / 2); }
  }
}
// onde a prévia está parada, se for dentro do plano (o servidor acerta na batida)
function edCorte(n) {
  const p = PV.d?.pecas.find(x => x.n === n), t = p ? pvTempo() : -1;
  return p && t > p.no_video + 0.1 && t < p.no_video + p.duracao - 0.1 ? +t.toFixed(3) : null;
}
$("#pn-acoes").onclick = ev => {
  const b = ev.target.closest("button[data-acao]");
  if (!b) return;
  b.blur();   // senão o espaço apertaria o botão de novo em vez de tocar
  edAcao(b.dataset.acao);
};
$("#pn-fechar").onclick = () => pvSelecionar(null);

// ------------------------------------------------------------------ trecho: deslizar dentro da cena
const inicioAtual = pl => EP.pend?.n === pl.n && EP.pend.faixa === pl.faixa ? EP.pend.ini : pl.inicio_fonte;
function edTrecho(pl, v) {
  const box = $("#pn-trecho"), a = v.cena_ini, b = v.cena_fim, L = pl.dur_fonte;
  box.hidden = a == null;
  EP.mostrar = null;
  if (a == null) return;
  const total = Math.max(b - a, L), folga = b - a - L, n = 12;
  box.innerHTML = `<div class="tr-faixa">${Array.from({ length: n }, (_, i) => {
    const img = miniatura(pl.arquivo, a + total * (i + 0.5) / n);
    return `<i${img ? ` style="background-image:url('${img}')"` : ""}></i>`;
  }).join("")}<div class="tr-janela"></div></div><small class="mudo"></small>`;
  const faixa = $(".tr-faixa", box), jan = $(".tr-janela", box), txt = $("small", box);
  jan.classList.toggle("fixa", folga < 0.1);
  EP.mostrar = ini => {
    jan.style.left = `${Math.max(0, (ini - a) / total * 100)}%`; jan.style.width = `${Math.min(100, L / total * 100)}%`;
    txt.textContent = folga < 0.1 ? "o plano usa a cena inteira"
      : `de ${fmtS(Math.max(0, ini - a))} a ${fmtS(ini - a + L)} numa cena de ${fmtS(b - a)}`
        + `${pl.trecho_manual || ini !== pl.inicio_fonte ? " · trecho escolhido por você" : ""} · arraste ou Alt + ← →`;
  };
  EP.mostrar(inicioAtual(pl));
  if (folga < 0.1) return;
  let x0 = null, ini0 = 0;
  const inicio = ev => ini0 + (ev.clientX - x0) / faixa.getBoundingClientRect().width * total;
  faixa.onpointerdown = ev => {
    if (ev.button !== 0) return;
    const r = faixa.getBoundingClientRect(), t = a + (ev.clientX - r.left) / r.width * total, atual = inicioAtual(pl);
    x0 = ev.clientX; ini0 = t >= atual && t <= atual + L ? atual : t - L / 2;   // clicou fora: a janela vai para lá
    faixa.setPointerCapture(ev.pointerId);
    if (PV.tocando) pvTocar(false);
    edDeslizar(pl, ini0, false);
  };
  faixa.onpointermove = ev => { if (x0 != null) edDeslizar(pl, inicio(ev), false); };
  faixa.onpointerup = faixa.onpointercancel = ev => {
    if (x0 == null) return;
    const novo = ev.type === "pointerup" ? inicio(ev) : pl.inicio_fonte;
    x0 = null;
    edDeslizar(pl, novo, false);
    edDescarregar();
  };
}
// mostra na hora (janela e prévia) e guarda um pouco depois, para vários toques seguidos virarem uma edição só
function edDeslizar(pl, ini, agendar = true) {
  const v = vistoDe(pl);
  if (v.cena_ini == null) { aviso("A cena deste plano saiu da triagem: troque a cena."); return; }
  ini = +Math.max(v.cena_ini, Math.min(ini, v.cena_fim - pl.dur_fonte)).toFixed(3);
  EP.pend = { n: pl.n, faixa: pl.faixa, ini };
  if (PV.sel === pl.n) EP.mostrar?.(ini);
  const p = PV.d?.pecas.find(x => x.n === pl.n);
  if (p) {
    (p.faixas?.[pl.faixa] || p).inicio = ini;
    cancelAnimationFrame(EP.raf);
    EP.raf = requestAnimationFrame(() => {
      const t = pvTempo();
      pvIr(t >= p.no_video && t < p.no_video + p.duracao ? t : p.no_video + 0.01, PV.tocando);
    });
  }
  clearTimeout(EP.t);
  if (agendar) EP.t = setTimeout(edDescarregar, 450);
}
async function edDescarregar() {
  clearTimeout(EP.t);
  const d = EP.pend;
  EP.pend = null;
  if (!d || takeDe(planoN(d.n), d.faixa)?.inicio_fonte === d.ini) return;
  await edLivre();
  await editarPlano({ acao: "trecho", n: d.n, inicio: d.ini, faixa: d.faixa });
}

// ------------------------------------------------------------------ legenda do plano
const LG = { n: 0, cena: "", gravando: Promise.resolve() };
const lgCampos = () => ({ tipo: $("#lg-tipo").value, texto: $("#lg-texto").value.trim(), sub: $("#lg-sub").value.trim(),
  hora: $("#lg-hora").checked, altura: $("#lg-altura").checked });
const lgIgual = (a, b) => (!a?.texto && !b?.texto) || (!!a && !!b && a.tipo === b.tipo && a.texto === b.texto
  && (a.tipo === "frase" || (a.sub === b.sub && a.hora === b.hora && a.altura === b.altura)));
function lgPainel(pl, v) {
  const outro = LG.n !== pl.n || LG.cena !== pl.cena, leg = pl.legenda, escrevendo = $("#pn-legenda").contains(document.activeElement);
  Object.assign(LG, { n: pl.n, cena: pl.cena });
  if (outro || !escrevendo) {      // quem está escrevendo não perde o que digitou
    $("#lg-tipo").value = leg?.tipo || "lugar"; $("#lg-texto").value = leg?.texto || ""; $("#lg-sub").value = leg?.sub || "";
    $("#lg-hora").checked = !!leg?.hora; $("#lg-altura").checked = !!leg?.altura;
  }
  const voo = v.voo || {};
  for (const [id, valor, nome] of [["#lg-hora", voo.hora, "hora"], ["#lg-altura", voo.altura == null ? null : `${voo.altura} m`, "altura"]]) {
    const el = $(id);
    el.disabled = !valor; el.nextElementSibling.textContent = valor ? `${nome} (${valor})` : nome;
    el.parentElement.title = valor ? (nome === "altura" ? "a altura do drone sobre o ponto da decolagem, mudando na tela com o voo" : "a hora em que a cena foi gravada")
      : `este arquivo não tem a ${nome} gravada`;
  }
  // os nomes que já estão no vídeo, para não digitar de novo quando ele volta ao mesmo lugar
  $("#lg-nomes").innerHTML = [...new Set(E.sb.plano.planos.map(p => p.legenda?.tipo === "lugar" ? p.legenda.texto : "").filter(Boolean))]
    .map(x => `<option value="${esc(x)}">`).join("");
  lgMostrar(v);
}
function lgMostrar(v = E.sb?.visual?.[LG.n - 1] || {}) {
  const c = lgCampos(), semTempo = (PV.d?.conferencia || []).find(x => x.tipo === "legenda" && x.ok === false && x.n === LG.n);
  $("#lg-baixo").hidden = c.tipo === "frase" || !c.texto;
  $("#lg-tirar").hidden = !c.texto;
  $("#lg-texto").placeholder = c.tipo === "frase" ? "ex.: o céu pegou fogo" : v.mudou_lugar ? "o vídeo muda de lugar aqui: escreva o nome" : "ex.: Praia da Pitória";
  $("#lg-info").textContent = semTempo && c.texto ? semTempo.texto : "";
}
// grava ao sair do campo, com Enter ou ao mudar uma opção; sem texto, a legenda sai. Guarda de que plano era o texto: o
// clique que tirou você do campo pode já estar abrindo outro
function lgGuardar() {
  const { n, cena } = LG, legenda = lgCampos();
  lgMostrar();
  LG.gravando = LG.gravando.then(edLivre).then(() => {
    const pl = planoN(n);
    if (pl?.cena === cena && !lgIgual(legenda, pl.legenda)) return editarPlano({ acao: "legenda", n, legenda }, null, { calmo: true });
  }).catch(e => aviso(e.message));
}
function lgEsperar() { return LG.gravando; }
for (const id of ["#lg-texto", "#lg-sub"]) {
  $(id).oninput = () => lgMostrar();
  $(id).onchange = lgGuardar;
  $(id).onkeydown = ev => { if (ev.key === "Enter") ev.target.blur(); };
}
for (const id of ["#lg-tipo", "#lg-hora", "#lg-altura"]) $(id).onchange = lgGuardar;
$("#lg-tirar").onclick = ev => { ev.currentTarget.blur(); $("#lg-texto").value = ""; lgGuardar(); };

// ------------------------------------------------------------------ desfazer e refazer
function edHistorico() {
  const h = E.sb?.plano ? E.sb.historico : null;
  $("#sb-hist").hidden = !h;
  if (!h) return;
  for (const [id, n, txt, tecla, verbo] of [["#bt-desfazer", h.desfazer, h.ultima, "Ctrl+Z", "desfazer"],
    ["#bt-refazer", h.refazer, h.proxima, "Ctrl+Y", "refazer"]]) {
    $(id).disabled = !n;
    $(id).title = n ? `${verbo}: ${txt} (${tecla})` : `nada para ${verbo}`;
  }
}
const edDesfazer = (refazer = false) => edFila(() => edVoltar(refazer));
async function edVoltar(refazer) {
  await edDescarregar();
  await ccGuardar();
  await lgEsperar();
  const h = E.sb?.historico;
  if (!h || !(refazer ? h.refazer : h.desfazer)) { aviso(refazer ? "Nada para refazer." : "Nada para desfazer.", "info", 1800); return; }
  const r = await editarPlano({ refazer }, r => `${refazer ? "Refeito" : "Desfeito"}: ${r.voltou}.`, { url: "/api/plano/desfazer" });
  if (r?.triagem) sincronizarCena(r.triagem.cena, r.triagem.resumo);
}
$("#bt-desfazer").onclick = ev => { ev.currentTarget.blur(); edDesfazer(); };
$("#bt-refazer").onclick = ev => { ev.currentTarget.blur(); edDesfazer(true); };

// ------------------------------------------------------------------ atalhos
const abrirAtalhos = () => $("#atalhos").showModal();
$("#bt-atalhos").onclick = abrirAtalhos;
$("#at-fechar").onclick = () => $("#atalhos").close();
function irParaPlano(passo) {
  const atual = planoAlvo();
  if (!atual) return;
  const n = Math.max(1, Math.min(E.sb.plano.planos.length, atual.n + passo));
  pvSelecionar(n); pvIrPlano(n);
}
document.addEventListener("keydown", ev => {
  if (!$("#aba-montar").classList.contains("ativa") || $("dialog[open]")) return;
  const el = ev.target, tipo = el.tagName === "INPUT" ? el.type : "";
  if (el.tagName === "TEXTAREA" || (tipo && !["checkbox", "range", "button"].includes(tipo))) return;  // escrevendo
  const k = ev.key.toLowerCase(), feito = f => { ev.preventDefault(); f(); };
  if (ev.ctrlKey || ev.metaKey) {
    if (ev.altKey) return;
    if (k === "z" && !ev.shiftKey) feito(() => edDesfazer());
    else if (k === "y" || k === "z") feito(() => edDesfazer(true));
    return;
  }
  if (k === "?") return feito(abrirAtalhos);
  if (el.tagName === "SELECT" || !E.sb?.plano || !PV.d) return;
  const seta = { arrowleft: -1, arrowright: 1 }[k];
  if (seta && tipo !== "range") return feito(() => {
    if (!ev.altKey) return irParaPlano(seta);
    const pl = planoAlvo();
    if (PV.sel !== pl.n) pvSelecionar(pl.n);
    const q = takeDe(pl);
    edDeslizar(q, inicioAtual(q) + seta * PASSO_TRECHO);
  });
  if (ev.altKey) return;
  if (k === "+" || k === "=") feito(() => edAcao("mais"));
  else if (k === "-" || k === "_") feito(() => edAcao("menos"));
  else if (k === "t") feito(() => edAcao("travar"));
  else if (k === "delete" && !ev.repeat) feito(() => edAcao("tirar"));
  else if (k === "escape" && PV.sel) feito(() => pvSelecionar(null));
});
