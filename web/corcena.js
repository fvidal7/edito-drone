// Edito Drone — cor de uma cena só (Etapa 8), no painel do plano do storyboard: correção de luz e cor, look próprio e
// força do look. Vale para a cena em todos os vídeos do voo (dronetools/cor_cena.py).
//
// Enquanto um controle anda, o servidor devolve a tabela de cor do plano com o ajuste (/api/plano/cor, nada é gravado)
// e a prévia ao vivo troca só a tabela das peças daquela cena, tocando ou parada. Ao parar, grava: um passo do Ctrl+Z.
// Usa de app.js: $, E, api, enc, esc, aviso, pv, guardado, guardar, editarPlano, opcoesCor; de cor.js: lkAjuste, LK_LUZ,
// LK_COR, TITULOS_GRUPO, lookDe, corLerTabela; de previa.js: PV, pvIrPlano, pvAoVivo, pvSolta; de editar.js: planoN, edLivre, edFila.

const CC_CONTROLES = ["exposicao", "contraste", "altas", "sombras", "temperatura", "matiz", "saturacao"];
const CC_ESPERA = 450;    // ms parado para gravar: vários toques no mesmo controle viram um passo só do desfazer
const CC = { cena: null, n: 0, onde: "", val: null, salvo: "", pend: false, t: 0, indo: false, outra: false, sem: null };

const ccVazia = () => ({ ajuste: {}, look: "", forca: 1 });
const ccDoServidor = c => ({ ajuste: { ...c?.ajuste }, look: c?.look || "", forca: c?.forca ?? 1 });
function ccCorpo(v = CC.val) {   // só o que muda alguma coisa; null = a cena segue o vídeo
  const ajuste = Object.fromEntries(CC_CONTROLES.filter(k => v.ajuste[k]).map(k => [k, v.ajuste[k]]));
  const c = { ...(Object.keys(ajuste).length ? { ajuste } : {}), ...(v.look ? { look: v.look } : {}), ...(v.forca !== 1 ? { forca: v.forca } : {}) };
  return Object.keys(c).length ? c : null;
}
const ccOnde = () => JSON.stringify([E.pasta, E.formato, E.recorte]);
const ccTituloLook = nome => lookDe(nome)?.titulo || nome;

// o que está diferente, em poucas palavras ("mais clara, mais quente · look Caribe")
function ccResumo(c) {
  if (!c) return "igual ao resto do vídeo";
  const a = c.ajuste || {}, p = [];
  const diz = (k, mais, menos) => a[k] && p.push(a[k] > 0 ? mais : menos);
  diz("exposicao", "mais clara", "mais escura"); diz("contraste", "mais contraste", "menos contraste");
  diz("altas", "claros mais fortes", "claros recuperados"); diz("sombras", "sombras abertas", "sombras fechadas");
  diz("temperatura", "mais quente", "mais fria"); diz("matiz", "mais magenta", "mais verde");
  diz("saturacao", "mais saturada", "menos saturada");
  if (c.look === "neutro") return [p.join(", "), "sem look"].filter(Boolean).join(" · ");   // sem look, a força não conta
  return [p.join(", "), c.look ? (lookDe(c.look) ? `look ${ccTituloLook(c.look)}` : "look próprio apagado: usa o do vídeo") : "",
    c.forca != null && c.forca !== 1 ? `look a ${Math.round(c.forca * 100)}%` : ""].filter(Boolean).join(" · ");
}

// ------------------------------------------------------------------ painel
function ccPainel(pl, v) {
  const box = $("#pn-cor"), cena = pl && !v.sumiu ? v.cena : null;
  box.hidden = !cena;
  if (CC.pend && (cena !== CC.cena || ccOnde() !== CC.onde)) ccGuardar();   // mudou de plano antes de gravar
  if (!cena) { CC.cena = null; return; }
  const salvo = JSON.stringify([ccOnde(), cena, v.cor || null]);
  const mesma = CC.cena === cena && CC.onde === ccOnde();
  CC.n = pl.n;
  // o controle na mão não é redesenhado, nem quando o que chegou é o que ele já mostra
  if (mesma && (CC.pend || CC.salvo === salvo || JSON.stringify(ccCorpo()) === JSON.stringify(ccCorpo(ccDoServidor(v.cor))))) {
    if (!CC.pend) CC.salvo = salvo;
    ccLooks(); return;
  }
  Object.assign(CC, { cena, onde: ccOnde(), val: ccDoServidor(v.cor), salvo, sem: null });
  ccMontar();
}
function ccLooks() {
  if (!CC.cena) return;
  const sel = $("#pn-look"), c = opcoesCor(), luz = CC.val.look;
  const doVideo = [c.look && c.look !== "neutro" ? ccTituloLook(c.look) : "", c.lut ? `LUT ${c.lut}` : ""].filter(Boolean).join(" + ") || "sem look";
  const opcao = (v, txt) => `<option value="${esc(v)}">${esc(txt)}</option>`;
  const html = opcao("", `o do vídeo (${doVideo})`) + opcao("neutro", "sem look nesta cena")
    + TITULOS_GRUPO.map(([g, titulo]) => {
      const ls = (E.inicio?.looks || []).filter(l => l.grupo === g && l.nome !== "neutro" && !l.erro);
      return ls.length ? `<optgroup label="${titulo}">${ls.map(l => opcao(l.nome, l.titulo)).join("")}</optgroup>` : "";
    }).join("");
  if (sel.dataset.html !== html) { sel.innerHTML = html; sel.dataset.html = html; }
  sel.value = lookDe(luz) ? luz : "";
  // sem look nem LUT não há o que enfraquecer
  const nada = luz ? luz === "neutro" : (!c.look || c.look === "neutro") && !c.lut;
  const f = $("#pn-cor-campos [data-k=forca]");
  if (f) { f.classList.toggle("desligado", nada); $("input", f).disabled = nada; }
  $("#pn-cor-resumo").textContent = ccResumo(ccCorpo());
  $("#pn-cor-zerar").disabled = $("#pn-cor-ver").disabled = !ccCorpo();
}
function ccMontar() {
  const box = $("#pn-cor-campos"), todos = Object.fromEntries([...LK_LUZ, ...LK_COR].map(c => [c[0], c]));
  box.innerHTML = "";
  for (const k of CC_CONTROLES) {
    const [, rotulo, min, fundo, dica] = todos[k];
    lkAjuste(box, rotulo, CC.val.ajuste[k] || 0, { min, fundo, dica }, v => { CC.val.ajuste[k] = v; ccMudou(); });
  }
  const por = lkAjuste(box, "Força do look", Math.round(CC.val.forca * 100), { min: 0, max: 150, unidade: "%",
    dica: "100% é a força do resto do vídeo; dois cliques voltam para 100%" }, v => { CC.val.forca = v / 100; mexido(); ccMudou(); });
  const l = box.lastElementChild, mexido = () => l.classList.toggle("mexido", CC.val.forca !== 1);
  l.dataset.k = "forca";
  l.ondblclick = ev => { ev.preventDefault(); if ($("input", l).disabled) return; por(100); CC.val.forca = 1; mexido(); ccMudou(); };
  mexido();
  ccLooks();
}

// ------------------------------------------------------------------ mexer, ver na hora, gravar
function ccMudou() {
  CC.pend = true;
  ccLooks();
  const p = PV.d?.pecas[PV.k];
  if (p && E.sb.visual?.[p.n - 1]?.cena !== CC.cena) pvIrPlano(CC.n);   // a prévia vai para a cena
  if (CC.indo) CC.outra = true; else ccPedir();   // um pedido por vez; ao voltar, sai o do último valor
  clearTimeout(CC.t);
  CC.t = setTimeout(ccGuardar, CC_ESPERA);
}
async function ccTabela(cor, n = CC.n) {
  return corLerTabela(await fetch("/api/plano/cor", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pasta: E.pasta, formato: E.formato, recorte: E.recorte, ...opcoesCor(), n, cor }) }));
}
async function ccPedir() {
  const cena = CC.cena;
  CC.indo = true; CC.outra = false;
  try {
    const t = await ccTabela(ccCorpo());
    if (CC.cena === cena) pvAoVivo(cena, t);
  } catch (e) { aviso(e.message); }
  finally { CC.indo = false; if (CC.outra && CC.cena) ccPedir(); }
}
async function ccGuardar() {
  clearTimeout(CC.t);
  if (!CC.pend) return;
  const { cena, n, onde } = CC, cor = ccCorpo(), [pasta, formato, recorte] = JSON.parse(onde);
  CC.pend = false;
  await edLivre();
  if (ccOnde() !== onde) {   // já está em outro voo ou formato: grava no de antes, sem mexer na tela
    api("/api/plano/editar", { pasta, formato, recorte, acao: "cor", n, cena, cor }).catch(e => aviso(e.message));
    return;
  }
  const r = await editarPlano({ acao: "cor", n, cena, cor }, null, { calmo: true });
  if (CC.pend) return;       // mexeu de novo enquanto gravava: a próxima gravação resolve
  if (!r && CC.cena === cena) { CC.salvo = ""; ccPainel(planoN(PV.sel), E.sb.visual?.[PV.sel - 1] || {}); }   // recusado: volta ao que estava
  pvSolta(!r);
}
$("#pn-look").onchange = ev => { CC.val.look = ev.target.value; ev.target.blur(); ccMudou(); };
$("#pn-cor-zerar").onclick = ev => { ev.currentTarget.blur(); CC.val = ccVazia(); ccMontar(); ccMudou(); };

// segurar: a cena com a cor do resto do vídeo
{
  const b = $("#pn-cor-ver"), ver = async sim => {
    if (!sim) {
      if (PV.semAjuste?.tex) PV.gl.gl.deleteTexture(PV.semAjuste.tex);
      PV.semAjuste = null; pvRedesenhar();
      return;
    }
    b.dataset.segura = "1";
    const p = PV.d?.pecas[PV.k], cena = CC.cena, chave = JSON.stringify([cena, CC.n, opcoesCor()]);
    if (p && E.sb.visual?.[p.n - 1]?.cena !== cena) pvIrPlano(CC.n);
    try {
      if (CC.sem?.chave !== chave) CC.sem = { chave, t: await ccTabela(null) };
      if (b.dataset.segura && CC.cena === cena) { PV.semAjuste = { cena, ...pvTexturaDe(CC.sem.t) }; pvRedesenhar(); }
    } catch (e) { aviso(e.message); }
  };
  b.onpointerdown = ev => { if (ev.button === 0 && !b.disabled) ver(true); };
  for (const e of ["pointerup", "pointerleave", "pointercancel", "blur"]) b.addEventListener(e, () => { if (b.dataset.segura) { b.dataset.segura = ""; ver(false); } });
  b.onkeydown = ev => { if ([" ", "Enter"].includes(ev.key) && !ev.repeat) { ev.preventDefault(); ver(true); } };
  b.onkeyup = () => { if (b.dataset.segura) { b.dataset.segura = ""; ver(false); } };
  const g = $("#pn-cor");
  g.open = guardado("grupo:pn-cor", false);
  g.addEventListener("toggle", () => guardar("grupo:pn-cor", g.open));
}
