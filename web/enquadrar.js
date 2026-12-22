// Edito Drone — ajustar o enquadramento de uma cena horizontal (Etapa 5): o take inteiro toca com o recorte por cima.
// "Seguir um assunto": clique nele e o recorte acompanha (dronetools/assunto.py). "Marcar à mão": arraste o recorte
// onde quiser; um ponto = parado, dois ou mais = vai de um ao outro. Vale para a cena, em todos os vídeos 9:16, 4:5 e 1:1.
// Numa cena vertical (eixo "y"), o mesmo escolhe a tira da altura que aparece numa faixa de 3 takes juntos.
// "Girar 90°": a cena entra inteira, girada, quando vai para a outra orientação (o horizontal no vídeo em pé, o vertical
// na faixa ou no 16:9). Sozinho, gira só o take com a câmera reta para baixo (dronetools/girar.py); aqui dá para escolher.
// No 16:9 uma cena vertical só entra girada: lá a tela mostra só o giro, sem recorte.
// Usa de app.js: $, $$, E, api, arq, enc, esc, aviso, fmtS, curto, guardado, guardar, infoFmt, recortado, aceitaTrios,
// carregarStoryboard, carregarVertical; de previa.js: PV, pvTocar.

const EQ = { d: null, trilha: null, modo: guardado("enq-modo", "assunto"), mudou: false, raf: 0, pedido: 0, ocupado: false, arrasto: null };
const JUNTO_MARCA = 0.3;   // s: arrastar a menos disso de um ponto muda esse ponto
const eqVideo = $("#eq-video");

// o recorte anda na largura (cena horizontal) ou na altura (cena vertical numa faixa de 3 takes)
const eqY = () => EQ.d?.eixo === "y";
const eqI = () => eqY() ? 1 : 0;
// no quadrado girar não ganha nada: lá vale sempre o recorte
const eqQuadrado = () => { const f = infoFmt(E.formato); return f.largura === f.altura; };
// 90 ou -90 se a cena entra girada inteira, 0 se recortada
const eqGiro = () => eqQuadrado() ? 0 : (EQ.d?.girar?.agora || 0);
// 16:9 aberto: a cena vertical entra girada ou fica de fora, e não há recorte para escolher
const eq169 = () => !recortado(E.formato);
const eqSemRecorte = () => !!eqGiro() || eq169();
// tamanho do recorte em fração do quadro, no eixo em que ele anda, no formato aberto (YouTube não recorta: mostra o
// 9:16); a faixa é um terço da altura do vídeo, na largura toda
function eqLargura() {
  if (eqY()) {
    const f = aceitaTrios(E.formato) ? infoFmt(E.formato) : { largura: 9, altura: 16 };
    return Math.min(1, f.altura / 3 / f.largura * EQ.d.largura / EQ.d.altura);
  }
  const f = recortado(E.formato) ? infoFmt(E.formato) : { largura: 9, altura: 16 };
  return Math.min(1, f.largura / f.altura * EQ.d.altura / EQ.d.largura);
}
function eqEm(pts, t) {    // valor (ou valores) no instante t, reta entre os pontos
  if (t <= pts[0][0]) return pts[0].slice(1);
  for (let i = 1; i < pts.length; i++) if (t <= pts[i][0]) {
    const a = pts[i - 1], b = pts[i], f = (t - a[0]) / Math.max(1e-6, b[0] - a[0]);
    return a.slice(1).map((v, k) => v + (b[k + 1] - v) * f);
  }
  return pts.at(-1).slice(1);
}
async function eqAbrir(id, t = null) {
  if (typeof PV !== "undefined" && PV.tocando) pvTocar(false);
  const pedido = ++EQ.pedido;
  EQ.d = null; EQ.trilha = null; EQ.mudou = false; EQ.t0 = t;
  eqVideo.removeAttribute("src"); eqVideo.load();
  $("#eq-titulo").textContent = `Enquadramento · ${id}`; $("#eq-cena").textContent = "";
  $("#enquadrar").classList.toggle("eixo-y", false); $("#eq-palco").classList.toggle("girado", false);
  eqEstado("abrindo…");
  $("#enquadrar").showModal();
  try {
    const d = await api(`/api/enquadramento/cena?pasta=${enc(E.pasta)}&id=${enc(id)}`);
    if (!d.proxy) {
      eqEstado("preparando a versão leve do take…");
      const r = await api("/api/proxy", { pasta: E.pasta, arquivo: d.arquivo });
      d.proxy = { rel: r.rel, v: Math.floor(r.mtime) };
    }
    if (pedido !== EQ.pedido) return;
    EQ.d = d;
    if (eqY() && !eq169()) $("#eq-titulo").textContent = `Tira da faixa · ${id}`;
    $("#eq-cena").textContent = `${curto(d.arquivo)} · ${fmtS(d.fim - d.inicio)}${!eqY() ? "" : eq169() ? " · take vertical: no 16:9 só entra girado" : " · a parte do take vertical que aparece na faixa"}`;
    eqVideo.src = arq(d.proxy.rel, d.proxy.v);
    eqEstado(); eqTela();
  } catch (e) { if (pedido === EQ.pedido) eqEstado(e.message, true); }
}
eqVideo.addEventListener("loadedmetadata", () => {
  const d = EQ.d; if (!d) return;
  eqVideo.currentTime = Math.max(d.inicio, Math.min(d.fim - 0.05, EQ.t0 ?? (d.inicio + d.fim) / 2));
});
for (const ev of ["seeked", "play", "pause"]) eqVideo.addEventListener(ev, () => eqQuadro());

function eqEstado(txt = "", ruim = false) {
  const el = $("#eq-msg");
  el.hidden = !txt; el.textContent = txt; el.classList.toggle("alerta", ruim);
}
// a forma do palco: o take como entra (girado ou não), em pé ou deitado
function eqForma() {
  const d = EQ.d, g = eqGiro(), palco = $("#eq-palco");
  $("#enquadrar").classList.toggle("eixo-y", eqY() !== !!g);       // em pé: a tela fica mais estreita
  palco.classList.toggle("girado", !!g);
  palco.classList.toggle("sem-recorte", eqSemRecorte());
  palco.style.aspectRatio = g ? `${d.altura} / ${d.largura}` : `${d.largura} / ${d.altura}`;
  palco.style.setProperty("--eq-giro", `${g}deg`);
  eqTamanho();
}
function eqTamanho() {     // o <video> girado ocupa o palco: a largura dele é a altura do palco, e vice-versa
  const palco = $("#eq-palco"), r = palco.getBoundingClientRect();
  palco.style.setProperty("--eq-w", `${r.width}px`); palco.style.setProperty("--eq-h", `${r.height}px`);
}
new ResizeObserver(eqTamanho).observe($("#eq-palco"));
// o que muda com o recorte, não com o tempo: botões, pontos na linha e o resumo
function eqTela() {
  const d = EQ.d; if (!d) return;
  const g = eqGiro(), gd = d.girar || {};
  eqForma();
  $("#eq-girar-linha").hidden = eqQuadrado();
  $$("#eq-girar button").forEach(b => {
    b.classList.toggle("ativo", +b.dataset.g === (gd.agora || 0));
    b.hidden = +b.dataset.g === 0 && eq169();       // no 16:9, não girar = ficar de fora: só pelos vídeos em pé
  });
  $("#eq-girar-info").textContent = gd.escolha != null ? (gd.escolha === 0 && eq169() ? "(escolha sua: não girar, e assim ela fica fora dos vídeos 16:9)" : "(escolha sua)")
    : gd.auto ? "(automático: a câmera olhou reto para baixo)" : "(automático: só gira com a câmera reta para baixo)";
  $("#eq-girar-auto").hidden = gd.escolha == null;
  // girado, a imagem entra inteira: não há recorte para mexer (no 16:9, nem sem girar)
  for (const s of ["#eq-modos", "#eq-ajuda", "#eq-marcas", "#eq-auto"]) $(s).hidden = eqSemRecorte();
  if (eqSemRecorte()) {
    $("#eq-resumo").textContent = !g ? "agora: não gira, e fica fora dos vídeos 16:9"
      : `agora: girado ${g > 0 ? "↻" : "↺"} 90°, ${!eqY() ? "a imagem inteira no vídeo em pé" : eq169() ? "a imagem inteira no vídeo 16:9" : "inteiro na faixa"}`;
    $("#eq-palco").classList.toggle("mira", false);
    eqQuadro();
    return;
  }
  $$("#eq-modos button").forEach(b => b.classList.toggle("ativo", b.dataset.modo === EQ.modo));
  $("#eq-palco").classList.toggle("mira", EQ.modo === "assunto");
  $("#eq-ajuda").textContent = EQ.modo === "assunto"
    ? "Pare num momento em que o assunto aparece bem e clique nele: o recorte passa a andar junto, na cena inteira."
    : "Pare onde quiser e arraste o recorte: marca um ponto ali. Com um ponto ele fica parado; com dois ou mais, vai de um ao outro.";
  const n = d.marcas?.length || 0;
  $("#eq-resumo").textContent = !d.manual ? (eqY() ? "agora: a tira do meio (automático)" : "agora: automático" + (d.pontos.length > 1 ? " (anda sozinho)" : ""))
    : d.modo === "assunto" ? "agora: segue o assunto" : n > 1 ? `agora: ${n} pontos marcados` : "agora: parado onde você pôs";
  $("#eq-auto").disabled = !d.manual;
  const pos = t => `${(t - d.inicio) / (d.fim - d.inicio) * 100}%`;
  $("#eq-marcas").innerHTML = (d.marcas || []).map((m, i) => `<button data-i="${i}" style="left:${pos(m[0])}" title="ponto em ${fmtS(m[0] - d.inicio)}: clique para ir até ele"></button>`).join("")
    + (d.assunto ? `<i style="left:${pos(d.assunto.t)}" title="onde você clicou no assunto"></i>` : "");
  eqQuadro();
}
// o que muda com o tempo: recorte, assunto, cursor
function eqQuadro() {
  cancelAnimationFrame(EQ.raf);
  const d = EQ.d; if (!d || !$("#enquadrar").open) return;
  let t = eqVideo.currentTime;
  if (!eqVideo.paused && t >= d.fim - 0.03) { eqVideo.currentTime = d.inicio; t = d.inicio; }
  const w = eqLargura(), x = EQ.arrasto ?? eqEm(d.pontos, t)[0], a = Math.max(0, Math.min(1 - w, x - w / 2));
  // o escuro antes do recorte, o recorte e o escuro depois: lado a lado ou um embaixo do outro
  const pct = v => `${v * 100}%`, faixa = (ini, tam) => eqY() ? { left: "0", width: "100%", top: pct(ini), height: pct(tam) }
    : { top: "0", height: "100%", left: pct(ini), width: pct(tam) };
  Object.assign($("#eq-esq").style, faixa(0, a));
  Object.assign($("#eq-janela").style, faixa(a, w));
  Object.assign($("#eq-dir").style, faixa(a + w, Math.max(0, 1 - w - a)));
  const tr = EQ.trilha, al = $("#eq-alvo");
  al.hidden = !tr || t < tr[0][0] - 0.1 || t > tr.at(-1)[0] + 0.1;
  if (!al.hidden) { const [ax, ay] = eqEm(tr, t); Object.assign(al.style, { left: `${ax * 100}%`, top: `${ay * 100}%` }); }
  $("#eq-cursor").style.left = `${Math.max(0, Math.min(1, (t - d.inicio) / (d.fim - d.inicio))) * 100}%`;
  $("#eq-tempo").textContent = `${fmtS(Math.max(0, t - d.inicio))} de ${fmtS(d.fim - d.inicio)}`;
  $("#eq-play").textContent = eqVideo.paused ? "▶ tocar" : "❚❚ pausar";
  $("#eq-tirar").hidden = eqSemRecorte() || eqMarcaAqui() < 0;
  if (!eqVideo.paused) EQ.raf = requestAnimationFrame(eqQuadro);
}
function eqMarcaAqui() {
  const ms = EQ.d?.marcas || [], t = eqVideo.currentTime;
  let m = -1;
  ms.forEach((p, i) => { if (Math.abs(p[0] - t) <= JUNTO_MARCA && (m < 0 || Math.abs(p[0] - t) < Math.abs(ms[m][0] - t))) m = i; });
  return m;
}
async function eqGuardar(url, corpo, espera) {
  if (EQ.ocupado) return null;
  const pedido = EQ.pedido, d = EQ.d;
  EQ.ocupado = true; $("#enquadrar").classList.add("ocupado"); eqEstado(espera);
  try {
    const r = await api(url, { pasta: E.pasta, id: d.id, ...corpo });
    if (pedido !== EQ.pedido) return null;
    EQ.mudou = true;
    EQ.trilha = r.trilha?.length ? r.trilha : null;
    EQ.d = { ...r, proxy: d.proxy };
    eqEstado(); eqTela();
    return r;
  } catch (e) { if (pedido === EQ.pedido) eqEstado(e.message, true); return null; }
  finally { EQ.ocupado = false; EQ.arrasto = null; $("#enquadrar").classList.remove("ocupado"); eqQuadro(); }
}
const eqMarcar = marcas => eqGuardar("/api/enquadramento/cena", marcas.length ? { marcas } : { automatico: true }, "");

// ------------------------------------------------------------------ mouse
{
  const palco = $("#eq-palco");
  const em = ev => { const r = palco.getBoundingClientRect(); return [(ev.clientX - r.left) / r.width, (ev.clientY - r.top) / r.height].map(v => Math.max(0, Math.min(1, v))); };
  let pega = 0;     // distância entre o mouse e o centro do recorte, para ele não pular ao ser pego
  palco.onpointerdown = async ev => {
    if (!EQ.d || EQ.ocupado || ev.button !== 0 || eqSemRecorte()) return;
    ev.preventDefault();
    eqVideo.pause();
    const [x, y] = em(ev);
    if (EQ.modo === "assunto") {
      const r = await eqGuardar("/api/enquadramento/seguir", { t: eqVideo.currentTime, x, y }, "seguindo o assunto pela cena…");
      if (r?.perdido != null) aviso(`O assunto some ou muda muito aos ${fmtS(r.perdido - r.inicio)}: confira dali em diante.`, "info", 7000);
      return;
    }
    const w = eqLargura(), c = Math.max(w / 2, Math.min(1 - w / 2, eqEm(EQ.d.pontos, eqVideo.currentTime)[0])), v = [x, y][eqI()];
    pega = Math.abs(v - c) <= w / 2 ? v - c : 0;
    EQ.arrasto = v - pega;
    palco.setPointerCapture(ev.pointerId);
    eqQuadro();
  };
  palco.onpointermove = ev => { if (EQ.arrasto != null && !EQ.ocupado) { EQ.arrasto = em(ev)[eqI()] - pega; eqQuadro(); } };
  palco.onpointerup = ev => {
    if (EQ.arrasto == null || EQ.ocupado) return;
    const w = eqLargura(), x = Math.max(w / 2, Math.min(1 - w / 2, em(ev)[eqI()] - pega));
    const ms = (EQ.d.marcas || []).map(m => [...m]), i = eqMarcaAqui();
    if (i >= 0) ms[i][1] = x; else ms.push([eqVideo.currentTime, x]);
    EQ.arrasto = x;
    eqMarcar(ms);
  };
  palco.onpointercancel = () => { if (!EQ.ocupado) { EQ.arrasto = null; eqQuadro(); } };
  const linha = $("#eq-linha"), ir = ev => {
    const r = linha.getBoundingClientRect(), d = EQ.d;
    eqVideo.currentTime = d.inicio + Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)) * (d.fim - d.inicio - 0.05);
  };
  linha.onpointerdown = ev => {
    if (!EQ.d) return;
    const b = ev.target.closest("button[data-i]");
    if (b) { eqVideo.pause(); eqVideo.currentTime = EQ.d.marcas[+b.dataset.i][0]; return; }
    linha.setPointerCapture(ev.pointerId); ir(ev);
  };
  linha.onpointermove = ev => { if (EQ.d && linha.hasPointerCapture(ev.pointerId)) ir(ev); };
}
function eqTocar() {
  const d = EQ.d; if (!d) return;
  if (!eqVideo.paused) { eqVideo.pause(); return; }
  if (eqVideo.currentTime < d.inicio || eqVideo.currentTime >= d.fim - 0.1) eqVideo.currentTime = d.inicio;
  eqVideo.play().catch(() => {});
}
$("#eq-play").onclick = ev => { ev.currentTarget.blur(); eqTocar(); };
$("#eq-tirar").onclick = () => { const i = eqMarcaAqui(); if (i >= 0) eqMarcar(EQ.d.marcas.filter((_, k) => k !== i)); };
$("#eq-auto").onclick = () => eqGuardar("/api/enquadramento/cena", { automatico: true }, "");
$$("#eq-girar button").forEach(b => b.onclick = () => { b.blur(); eqGuardar("/api/enquadramento/girar", { girar: +b.dataset.g }, ""); });
$("#eq-girar-auto").onclick = () => eqGuardar("/api/enquadramento/girar", { girar: null }, "");
$$("#eq-modos button").forEach(b => b.onclick = () => { EQ.modo = b.dataset.modo; guardar("enq-modo", EQ.modo); b.blur(); eqTela(); });
$("#eq-fechar").onclick = () => $("#enquadrar").close();
$("#enquadrar").addEventListener("keydown", ev => {
  if (ev.code === "Space" && !ev.target.closest("button")) { ev.preventDefault(); eqTocar(); }
});
$("#enquadrar").addEventListener("close", () => {
  EQ.pedido++; cancelAnimationFrame(EQ.raf);
  eqVideo.pause(); eqVideo.removeAttribute("src"); eqVideo.load();
  if (!EQ.mudou) return;
  if ($("#aba-vertical").classList.contains("ativa")) carregarVertical();
  carregarStoryboard();     // a prévia e as miniaturas com o recorte novo
});
