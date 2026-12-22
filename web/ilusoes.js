// Edito Drone — ilusões (dronetools/ilusoes.py): o mesmo céu, a virada de mundo, o espelho e o planetinha.
//
// Aqui estão a prévia ao vivo delas e os controles, usados no painel do plano (Gerar vídeo) e na aba Ilusões (soltas.js).
// Na prévia, cada take é desenhado como sempre (previa.js: cor, recorte, nível) numa textura, e um segundo desenho junta
// as texturas com a mesma conta do render (_Ceu, _Virada, _Espelho e _Planeta): mudou lá, mude aqui.
// Usa de app.js: $, $$, E, enc, esc, aviso, fmtS, opcoesCor, recortado, editarPlano; de previa.js: PV, pvPintar, pvVinheta, pvSelecionar;
// de editar.js: takeDe, vistoDe, planoN, edFila, edDescarregar.

const IL_TIPOS = {
  ceu: { nome: "Mesmo céu", takes: 2, lados: ["de pé", "de ponta-cabeça"], sobre: "dois lugares dividem o céu, um deles de ponta-cabeça" },
  virada: { nome: "Virada de mundo", takes: 2, lados: ["de onde sai", "aonde chega"], sobre: "a câmera sobe para o céu, dá meia-volta e pousa em outro lugar" },
  espelho: { nome: "Espelho", takes: 1, lados: [], sobre: "metade do take e o reflexo dela: um lugar simétrico que não existe" },
  planeta: { nome: "Planetinha", takes: 1, lados: [], sobre: "o chão vira uma bola girando no céu" },
};
// os mesmos limites de ilusoes.FAIXAS_DOS_AJUSTES e OPCOES
const IL_AJUSTES = {
  ceu: [{ k: "ceu", nome: "Céu", min: 0.2, max: 0.6, padrao: 0.36, dica: "quanto da tela fica para o céu" },
    { k: "deitado", nome: "Posição", opcoes: [[null, "automática"], [true, "um chão de cada lado"], [false, "um em cima, outro embaixo"]],
      dica: "com um chão de cada lado, um take horizontal entra inteiro num vídeo em pé" }],
  virada: [{ k: "ritmo", nome: "Ritmo", opcoes: [["suave", "suave"], ["rapido", "rápido"]], dica: "quanto a câmera demora para embalar e pousar" }],
  espelho: [{ k: "eixo", nome: "Dobra", min: 0.05, max: 0.95, padrao: 0.5, dica: "em que ponto da largura do take fica a linha do reflexo" },
    { k: "lado", nome: "Reflete", opcoes: [["dir", "o que está à direita da dobra"], ["esq", "o que está à esquerda da dobra"]] }],
  planeta: [{ k: "tamanho", nome: "Tamanho", min: 0.18, max: 0.42, padrao: 0.3, dica: "o raio da bola, em relação ao lado menor da tela" }],
};
const ilNome = il => IL_TIPOS[il?.tipo]?.nome || "";
const ilPct = v => `${Math.round(v * 100)}%`;
// os controles dos ajustes `il` dentro de `box`; `mudou({ajuste: valor})` quando você solta
function ilControles(box, il, mudou, vendo) {
  box.innerHTML = IL_AJUSTES[il.tipo].map((a, i) => a.opcoes
    ? `<label class="inline" title="${esc(a.dica || "")}">${a.nome} <select data-i="${i}">${a.opcoes.map(([v, t], j) =>
      `<option value="${j}"${(il[a.k] ?? null) === v || (il[a.k] == null && !j) ? " selected" : ""}>${t}</option>`).join("")}</select></label>`
    : `<label class="inline il-faixa" title="${esc(a.dica || "")}">${a.nome} <input type="range" data-i="${i}" min="${a.min}" max="${a.max}" step="0.01" value="${il[a.k] ?? a.padrao}">
      <output>${ilPct(il[a.k] ?? a.padrao)}</output></label>`).join("");
  $$("[data-i]", box).forEach(el => {
    const a = IL_AJUSTES[il.tipo][+el.dataset.i], valor = () => a.opcoes ? a.opcoes[+el.value][0] : +el.value;
    if (!a.opcoes) el.oninput = () => { el.nextElementSibling.textContent = ilPct(valor()); vendo?.({ [a.k]: valor() }); };
    el.onchange = () => { el.blur(); mudou({ [a.k]: valor() }); };
  });
}

// ------------------------------------------------------------------ a imagem da ilusão nos cartões e na fita
// embaixo dela fica a miniatura do take: aparece enquanto a imagem carrega ou se ela falhar
function ilFundo(n, reserva) {
  const v = E.sb?.visual?.[n - 1];
  const q = new URLSearchParams({ pasta: E.pasta, formato: E.formato, recorte: E.recorte || "", ...opcoesCor(), n, v: v?.ilusao || "" });
  return `url('/api/plano/ilusao?${q}')` + (reserva ? `, url('${reserva}')` : "");
}

// ------------------------------------------------------------------ painel do plano
function ilPainel(pl) {
  const sel = $("#pn-ilusao"), box = $("#pn-il"), il = pl.ilusao;
  sel.value = il?.tipo || "";
  sel.disabled = !!pl.faixas && !il;
  sel.title = sel.disabled ? "separe os 3 takes antes" : "";
  box.hidden = !il;
  if (!il) return;
  const dois = !!pl.faixas, lados = IL_TIPOS[il.tipo].lados, k = PV.faixa ? 1 : 0;
  $("#pn-il-nome").textContent = ilNome(il);
  const takes = $("#pn-il-takes");
  takes.hidden = !dois;
  takes.innerHTML = !dois ? "" : [0, 1].map(i => {
    const x = takeDe(pl, i), vx = vistoDe(x);
    return `<button data-k="${i}" class="${i === k ? "ativo" : ""}" title="${lados[i]}" style="${vx.img ? `background-image:url('${arq(vx.img)}')` : ""}"><span>${x.cena}</span>${vx.nunca ? "<em>⛔</em>" : ""}</button>`;
  }).join("");
  $$("button", takes).forEach(b => b.onclick = () => { if (+b.dataset.k !== k) { edDescarregar(); PV.faixa = +b.dataset.k; pvSelecionar(PV.sel); } });
  $("#pn-il-dica").textContent = dois ? `Escolhido: ${takeDe(pl).cena}, ${lados[k]}. Trecho, cena, nível e cor valem só para ele.` : IL_TIPOS[il.tipo].sobre + ".";
  ilControles($("#pn-il-ajustes"), il, m => edFila(() => editarPlano({ acao: "ilusao_ajuste", n: pl.n, ajustes: m })));
  const corte = $("#pn-il-corte");
  corte.hidden = il.tipo !== "virada" || pl.batidas < 2;
  if (!corte.hidden) {
    $("output", corte).textContent = `${il.corte} de ${pl.batidas}`;
    $("[data-passo='-1']", corte).disabled = il.corte <= 1;
    $("[data-passo='1']", corte).disabled = il.corte >= pl.batidas - 1;
  }
  $("[data-il=inverter]").hidden = !dois;
  $("[data-il=desfazer]").textContent = il.tipo === "virada" ? "Desfazer: volta a ser dois planos" : dois ? "Desfazer: fica só este take" : "Desfazer";
}
$("#pn-ilusao").onchange = ev => {
  const pl = planoN(PV.sel), tipo = ev.target.value;
  ev.target.blur();
  if (!pl) return;
  edFila(async () => {
    const antes = PV.faixa;
    PV.faixa = 0;
    const r = tipo ? await editarPlano({ acao: "ilusao", n: pl.n, tipo }, r => {
      const novo = r.plano.planos[pl.n - 1], cenas = [novo.cena, ...(novo.faixas || []).map(f => f.cena)];
      return tipo === "virada" ? `Virada da ${cenas[0]} para a ${cenas[1]}: os dois planos viraram um, com a passagem na batida em que estava o corte. Ctrl+Z desfaz.`
        : tipo === "ceu" ? (cenas[0] === cenas[1] ? `Mesmo céu: o mundo da ${cenas[0]} dobrado sobre ele mesmo. ` : `Mesmo céu: ${cenas.join(" + ")}. `) + "Para trocar uma cena, clique nela no painel; Ctrl+Z desfaz."
          : `${IL_TIPOS[tipo].nome}: ${cenas[0]}. Ctrl+Z desfaz.`;
    }) : await editarPlano({ acao: "separar", n: pl.n });
    if (!r) { PV.faixa = antes; ilPainel(planoN(pl.n) || pl); }
    else if (!tipo) PV.faixa = 1;
  });
};
$("#pn-il").onclick = ev => {
  const b = ev.target.closest("button[data-il]"), pl = planoN(PV.sel);
  if (!b || !pl?.ilusao) return;
  b.blur();
  edFila(async () => {
    if (b.dataset.il === "corte") return editarPlano({ acao: "ilusao_ajuste", n: pl.n, ajustes: { corte: pl.ilusao.corte + +b.dataset.passo } });
    if (b.dataset.il === "inverter") return editarPlano({ acao: "faixas", n: pl.n, de: 0, para: 1 });
    const faixa = pl.faixas && pl.ilusao.tipo !== "virada" ? (PV.faixa ? 1 : 0) : null;
    if (await editarPlano({ acao: "separar", n: pl.n, faixa })) PV.faixa = 1;
  });
};

// ------------------------------------------------------------------ a virada, no tempo (ilusoes.passo e ilusoes.camera)
const IL = { gl: null, alvos: [], GIRO_JUNTO: 0.85, ZOOM_GIRO: 0.2, OBTURADOR: 0.62, PASSO_BORRAO: 8, MAX_BORRAO: 16 };
const ilSuave = (a, b, x) => { const t = Math.max(0, Math.min(1, (x - a) / Math.max(b - a, 1e-6))); return t * t * (3 - 2 * t); };
function ilPasso(a, t, junto = 1) {
  const [w1, w2] = a.w.map(w => w * junto), sobe = x => { const w = x < 0 ? w1 : w2; return (w1 + w * Math.tanh(x / w)) / (w1 + w2); };
  const p0 = sobe(-a.em), p1 = sobe(a.dur - a.em);
  return Math.max(0, Math.min(1, (sobe(t - a.em) - p0) / (p1 - p0)));
}
function ilCamera(a, t, asp) {
  const p = ilPasso(a, t), th = Math.PI * ilPasso(a, t, IL.GIRO_JUNTO), de = a.d / 2 + 0.5 - a.hz[0], para = -a.d / 2 - 0.5 + a.hz[1];
  const cobre = Math.max(1, Math.abs(Math.cos(th)) + Math.abs(Math.sin(th)) / asp);
  return [de + (para - de) * p, th, 1 + (cobre - 1) * IL.ZOOM_GIRO];
}

// ------------------------------------------------------------------ WebGL
// a, b: os takes já com a cor. A tela "de pé" (s: x de 0 a 1, y para baixo) tem um mundo embaixo (o take a) e o outro em
// cima, virado; `ma` e `mb` levam s ao quadro de cada um (deslocamento, escala)
const IL_COMUM = `#version 300 es
precision highp float; precision highp int; precision highp sampler2D;
uniform sampler2D a, b;
uniform vec4 ma, mb;
uniform vec2 emenda0;    // o céu em comum, onde a cor dos dois é comparada
vec3 le(sampler2D s, vec2 q) { return textureLod(s, vec2(q.x, 1.0 - q.y), 0.0).rgb; }
`;
const IL_VS = IL_COMUM + `
in vec2 p; out vec2 uv; flat out vec3 ganho;
uniform int tipo;
void main() {
  uv = vec2(p.x * 0.5 + 0.5, 0.5 - p.y * 0.5); gl_Position = vec4(p, 0.0, 1.0);
  ganho = vec3(0.0);
  if (tipo > 1) return;
  vec3 sa = vec3(0.0), sb = vec3(0.0);
  for (int i = 0; i < 12; i++) for (int j = 0; j < 8; j++) {
    vec2 s = vec2((float(i) + 0.5) / 12.0, mix(emenda0.x, emenda0.y, (float(j) + 0.5) / 8.0));
    sa += le(a, ma.xy + s * ma.zw); sb += le(b, mb.xy + s * mb.zw);
  }
  ganho = clamp(0.5 * log((sa / 96.0 * 255.0 + 1.0) / (sb / 96.0 * 255.0 + 1.0)), -0.275, 0.275);
}`;
const IL_FS = IL_COMUM + `
in vec2 uv; flat in vec3 ganho; out vec4 cor;
uniform int tipo, quantas;           // 0 mesmo céu, 1 virada, 2 espelho, 3 planetinha
uniform bool deitado, esquerda;
uniform vec2 emenda, longe;          // o degradê entre os dois; a que distância dele a correção de cor acaba (cima, baixo)
uniform vec2 alto;                   // virada: onde começa a tela comprida e quanto ela tem
uniform float asp, forca, vinheta, fade, raio, hz, gira, pixels;
uniform vec3 cam[${IL.MAX_BORRAO}];
const float PI = 3.141592653589793;
float dobra(float v) { return 1.0 - abs(1.0 - mod(v, 2.0)); }
float peso(float d) { return 0.25 + 0.75 * (1.0 - smoothstep(0.0, 1.0, d)); }
vec3 dois(vec2 s) {
  float meio = (emenda0.x + emenda0.y) * 0.5, m = smoothstep(emenda.x, emenda.y, s.y);
  vec3 baixo = le(a, ma.xy + s * ma.zw) * exp(-ganho * forca * peso((s.y - meio) / longe.y));
  vec3 cima = le(b, mb.xy + s * mb.zw) * exp(ganho * forca * peso((meio - s.y) / longe.x));
  return mix(cima, baixo, m);
}
void main() {
  vec3 c = vec3(0.0);
  if (tipo == 0) c = dois(deitado ? vec2(1.0 - uv.y, uv.x) : uv);
  else if (tipo == 1) {
    vec2 q = (uv - 0.5) * vec2(asp, 1.0);
    for (int i = 0; i < quantas; i++) {
      float co = cos(cam[i].y), se = sin(cam[i].y);
      vec2 r = vec2(co * q.x - se * q.y, se * q.x + co * q.y) / cam[i].z;
      c += dois(vec2(dobra(r.x / asp + 0.5), alto.x + alto.y * dobra((cam[i].x + r.y - alto.x) / alto.y)));
    }
    c /= float(quantas);
  } else if (tipo == 2) {
    float x = abs(uv.x - 0.5) * 2.0;
    c = le(a, ma.xy + vec2(esquerda ? 1.0 - x : x, uv.y) * ma.zw);
  } else {
    vec2 q = (uv - 0.5) * vec2(asp, 1.0);
    float r = length(q), borda = length(vec2(asp, 1.0)) * 0.5;
    float v = r < raio ? 1.0 - (1.0 - hz) * pow(clamp(r / raio, 0.0, 1.0), 0.8) : hz * (1.0 - pow(clamp((r - raio) / (borda - raio), 0.0, 1.0), 0.85));
    float u = abs(mod(atan(q.x, -q.y) + 4.0 * PI + gira, 2.0 * PI) / PI - 1.0);
    c = textureLod(a, vec2(u, 1.0 - v), clamp(log2(float(textureSize(a, 0).x) / (PI * max(r * pixels, 1.0))), 0.0, 3.0)).rgb;
  }
  if (vinheta > 0.0) {
    float d = length((uv - 0.5) * vec2(asp, 1.0)) / (length(vec2(asp, 1.0)) * 0.5);
    c *= d > 1.0 ? 0.0 : pow(cos(vinheta * d), 4.0);
  }
  cor = vec4(c * fade, 1.0);
}`;
function ilGl(G) {
  if (IL.gl !== null) return IL.gl;
  const { gl } = G;
  try {
    const pr = gl.createProgram();
    for (const [tipo, src] of [[gl.VERTEX_SHADER, IL_VS], [gl.FRAGMENT_SHADER, IL_FS]]) {
      const s = gl.createShader(tipo); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      gl.attachShader(pr, s);
    }
    gl.bindAttribLocation(pr, G.loc, "p");        // o mesmo quadrado do desenho comum
    gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(pr));
    gl.useProgram(pr);
    const u = {};
    for (const k of ["a", "b", "ma", "mb", "emenda0", "tipo", "quantas", "deitado", "esquerda", "emenda", "longe", "alto", "asp", "forca",
      "vinheta", "fade", "raio", "hz", "gira", "pixels", "cam"]) u[k] = gl.getUniformLocation(pr, k);
    gl.uniform1i(u.a, 3); gl.uniform1i(u.b, 4);
    IL.gl = { pr, u };
  } catch (e) { console.error("prévia: ilusão", e); IL.gl = false; }
  gl.useProgram(G.pr);
  return IL.gl;
}
// a textura em que o take `k` é desenhado antes de entrar na ilusão
function ilAlvo(gl, k, w, h) {
  const velho = IL.alvos[k];
  if (velho?.w === w && velho.h === h) return velho;
  if (velho) { gl.deleteTexture(velho.tex); gl.deleteFramebuffer(velho.fb); }
  const tex = gl.createTexture(), fb = gl.createFramebuffer();
  gl.activeTexture(gl.TEXTURE3 + k); gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
  for (const [p, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
    [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, p, v);
  gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  gl.activeTexture(gl.TEXTURE0);
  return IL.alvos[k] = { tex, fb, w, h };
}
// a peça `p`, uma ilusão, `tau` s depois do começo dela; `pares`: os takes e os <video> deles
function ilDesenhar(p, pares, tau, fade, G, ctx) {
  const cv = $("#pv-canvas"), W = cv.width, H = cv.height, asp = W / H, a = p.ilusao, I = G && ilGl(G);
  if (!I) {   // sem WebGL: só o take que está na tela, sem a ilusão
    const k = a.tipo === "virada" && ilPasso(a, tau) > 0.5 ? 1 : 0, [q, v] = pares[k];
    return pvPintar(a.tipo === "virada" ? q : { ...q, recorte: { tipo: "cobrir" } }, v, tau, fade, G, ctx);
  }
  const { gl } = G, { u } = I;
  const alvos = pares.map(([q, v], k) => {
    const al = a.tipo === "virada" ? ilAlvo(gl, k, W, H) : ilAlvo(gl, k, v.videoWidth, v.videoHeight);
    pvPintar(q, v, tau, 1, G, ctx, al);
    return al;
  });
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  alvos.forEach((al, k) => { gl.activeTexture(gl.TEXTURE3 + k); gl.bindTexture(gl.TEXTURE_2D, al.tex); });
  gl.activeTexture(gl.TEXTURE3);
  if (a.tipo === "planeta") gl.generateMipmap(gl.TEXTURE_2D);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, a.tipo === "planeta" ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR);
  if (alvos.length < 2) { gl.activeTexture(gl.TEXTURE4); gl.bindTexture(gl.TEXTURE_2D, alvos[0].tex); }
  gl.activeTexture(gl.TEXTURE0);
  gl.useProgram(I.pr);
  gl.viewport(0, 0, W, H);
  gl.uniform1i(u.tipo, ["ceu", "virada", "espelho", "planeta"].indexOf(a.tipo));
  gl.uniform1f(u.asp, asp); gl.uniform1f(u.fade, fade); gl.uniform1f(u.pixels, H);
  gl.uniform1f(u.vinheta, pvVinheta(pares[0][0]));
  if (a.tipo === "ceu") {
    const [x, y, w, h] = a.janelas[0], [X, Y, L, A] = a.janelas[1], [e0, e1] = a.emenda, meio = (e0 + e1) / 2;
    gl.uniform4f(u.ma, x, y, w, h); gl.uniform4f(u.mb, X + L, Y + A, -L, -A);
    gl.uniform2f(u.emenda0, e0, e1); gl.uniform2f(u.emenda, e0, Math.max(e1, e0 + 1e-4)); gl.uniform2f(u.longe, meio, 1 - meio);
    gl.uniform1f(u.forca, 1); gl.uniform1i(u.deitado, a.deitado ? 1 : 0);
  } else if (a.tipo === "virada") {
    const topo = -a.d / 2 - (1 - a.hz[1]), alt = a.d / 2 + (1 - a.hz[0]) - topo, ya = topo + alt - 1;
    const pp = ilPasso(a, tau), borda = pp < 0.5 ? ya : topo + 1, s = 1 - (1 - Math.min(1, Math.min(pp, 1 - pp) / 0.35)) ** 2;
    const [m0, m1] = a.emenda.map(v => borda + (v - borda) * s);
    gl.uniform4f(u.ma, 0, -ya, 1, 1); gl.uniform4f(u.mb, 1, 1 + topo, -1, -1);
    gl.uniform2f(u.emenda0, ...a.emenda); gl.uniform2f(u.emenda, m0, Math.max(m1, m0 + 1e-4)); gl.uniform2f(u.longe, 0.75, 0.75);
    gl.uniform1f(u.forca, ilSuave(0, 0.3, pp) * (1 - ilSuave(0.7, 1, pp))); gl.uniform2f(u.alto, topo, alt);
    // o borrão do movimento: a média de alguns instantes dentro do quadro
    const dt = IL.OBTURADOR / PV.d.fps_v, c0 = ilCamera(a, tau - dt / 2, asp), c1 = ilCamera(a, tau + dt / 2, asp);
    const canto = (c, x, y) => [(Math.cos(c[1]) * x - Math.sin(c[1]) * y) / c[2], c[0] + (Math.sin(c[1]) * x + Math.cos(c[1]) * y) / c[2]];
    const anda = Math.max(...[[-asp / 2, -0.5], [asp / 2, -0.5]].map(([x, y]) => { const p0 = canto(c0, x, y), p1 = canto(c1, x, y); return Math.hypot(p1[0] - p0[0], p1[1] - p0[1]); })) * H;
    const n = Math.min(IL.MAX_BORRAO, Math.floor(anda / (IL.PASSO_BORRAO * W / 1080)) + 1);
    gl.uniform1i(u.quantas, n);
    gl.uniform3fv(u.cam, new Float32Array(Array.from({ length: IL.MAX_BORRAO }, (_, i) => ilCamera(a, tau + dt * ((Math.min(i, n - 1) + 0.5) / n - 0.5), asp)).flat()));
  } else if (a.tipo === "espelho") {
    gl.uniform4f(u.ma, ...a.janela); gl.uniform1i(u.esquerda, a.lado === "esq" ? 1 : 0);
  } else {
    gl.uniform1f(u.raio, a.raio); gl.uniform1f(u.hz, a.hz); gl.uniform1f(u.gira, a.volta * tau * Math.PI / 180);
  }
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  gl.useProgram(G.pr);
}
