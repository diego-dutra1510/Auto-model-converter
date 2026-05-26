import os
import time
import base64
import json
from selenium import webdriver
from selenium.webdriver.chrome.options import Options


BASE_PATH   = os.path.dirname(os.path.abspath(__file__))   # pasta do .py
MODELOS_DIR = os.path.join(BASE_PATH, "modelos")
TEXTURAS_DIR = os.path.join(BASE_PATH, "texturas")
OUTPUT_DIR  = os.path.join(BASE_PATH, "output")
os.makedirs(OUTPUT_DIR, exist_ok=True)

BRAVE_PATH = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
BLOCKBENCH_URL = "https://web.blockbench.net/"

def criar_driver():
    opts = Options()
    opts.binary_location = BRAVE_PATH
    opts.add_argument("--disable-popup-blocking")
    opts.add_argument("--disable-infobars")
    opts.add_argument("--no-default-browser-check")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    driver = webdriver.Chrome(options=opts)
    driver.set_script_timeout(120)
    return driver


def aguardar_blockbench(driver, tentativas=60):
    """Espera os objetos globais vitais do Blockbench ficarem disponíveis."""
    print(">>> Aguardando Blockbench carregar...")
    for i in range(tentativas):
        pronto = driver.execute_script(
            "return typeof Codecs !== 'undefined'"
            " && typeof Formats !== 'undefined'"
            " && typeof Texture !== 'undefined'"
            " && typeof ModelProject !== 'undefined'"
        )
        if pronto:
            print(f"    Blockbench pronto após {i+1}s.")
            return True
        time.sleep(1)
    raise TimeoutError("Blockbench não carregou após 60 segundos.")



JS_DIAGNOSTICO = r"""
let callback = arguments[arguments.length - 1];
(function() {
    try {
        let info = {
            formatKeys:  Object.keys(Formats),
            codecKeys:   Object.keys(Codecs),
            projectType: typeof Project,
            projectVal:  String(Project).slice(0, 60)
        };
        callback(info);
    } catch(e) {
        callback({err: e.message});
    }
})();
"""

JS_CONVERSOR = r"""
let callback = arguments[arguments.length - 1];
let modelJson = arguments[0];
let texB64    = arguments[1];
let corNome   = arguments[2];

(async function () {
    try {
        // 1. SUPRIMIR UI
        if (typeof Dialog !== "undefined") {
            Dialog.prototype.show      = function () { return this; };
            Dialog.prototype.showQuick = function () { return this; };
        }
        if (typeof Blockbench !== "undefined") {
            if (Blockbench.showMessageBox)
                Blockbench.showMessageBox = function (o, cb) { if (cb) cb(0); };
            if (Blockbench.showQuickMessage)
                Blockbench.showQuickMessage = function () {};
        }
        if (typeof Settings !== "undefined") {
            let flag = Settings.get("show_project_settings_on_new");
            if (flag) flag.value = false;
        }

        // 2. FECHAR PROJETOS ANTERIORES
        ModelProject.all.slice().forEach(p => { try { p.close(); } catch(e) {} });
        await new Promise(r => setTimeout(r, 300));

        // 3. PARSEAR MODELO
        let modelData;
        try { modelData = JSON.parse(modelJson); }
        catch (e) { throw new Error("JSON invalido: " + e.message); }

        // 4. CODEC E FORMATO
        let codec = Codecs["bedrock"];
        let fmt   = Formats["bedrock"];
        if (!codec) throw new Error("Codecs bedrock nao encontrado.");
        if (!fmt)   throw new Error("Formats bedrock nao encontrado.");

        // 5. CRIAR PROJETO
        newProject(fmt);
        await new Promise(r => setTimeout(r, 500));
        if (!Project || typeof Project !== "object") {
            throw new Error("newProject() falhou: " + typeof Project);
        }

        // 6. CARREGAR MODELO
        codec.load(modelData, { path: "model.geo.json" });
        await new Promise(r => setTimeout(r, 600));

        // 7. INJETAR TEXTURA
        Texture.all.slice().forEach(t => { try { t.remove(); } catch(e) {} });
        let tex = new Texture({
            name:  corNome,
            path:  corNome + ".png",
            saved: true
        }).add(false);
        tex.source = "data:image/png;base64," + texB64;
        tex.saved  = true;
        if (tex.updateSource) tex.updateSource("data:image/png;base64," + texB64);
        if (typeof tex.apply === "function") tex.apply();
        if (typeof Canvas !== "undefined" && Canvas.updateAll) Canvas.updateAll();
        await new Promise(r => setTimeout(r, 300));

        // 8. OBTER gLTF JSON via compile()
        // No Blockbench 5.x compile() retorna string JSON independente de {binary:true}
        let gltfCodec = Codecs["gltf"];
        if (!gltfCodec) throw new Error("Codecs gltf nao encontrado.");

        let gltfStr = await gltfCodec.compile({ binary: false });
        if (!gltfStr || typeof gltfStr !== "string") {
            throw new Error("compile() nao retornou string. Tipo: " + typeof gltfStr);
        }

        // 9. CONVERTER glTF JSON -> GLB BINARIO manualmente
        // Spec GLB: https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html#glb-file-format-specification
        //
        // Estrutura: [header 12b] [chunk0: JSON] [chunk1: BIN (opcional)]
        // Header:    magic(4) + version(4) + length(4)
        // Chunk:     chunkLength(4) + chunkType(4) + chunkData(N) + padding
        // chunkType JSON = 0x4E4F534A, BIN = 0x004E4942

        let enc      = new TextEncoder();
        let jsonBytes = enc.encode(gltfStr);

        // Padding: JSON chunk deve ser multiplo de 4 (pad com espaco 0x20)
        let jsonPadded = jsonBytes.length % 4 === 0
            ? jsonBytes
            : (() => {
                let padded = new Uint8Array(jsonBytes.length + (4 - jsonBytes.length % 4));
                padded.set(jsonBytes);
                padded.fill(0x20, jsonBytes.length); // espaco ASCII
                return padded;
            })();

        // Tamanhos
        let headerSize    = 12;
        let chunkHeaderSz = 8;
        let totalLength   = headerSize + chunkHeaderSz + jsonPadded.length;

        let glb    = new ArrayBuffer(totalLength);
        let view   = new DataView(glb);
        let offset = 0;

        // Header
        view.setUint32(offset, 0x46546C67, true); offset += 4; // magic "glTF"
        view.setUint32(offset, 2,           true); offset += 4; // version 2
        view.setUint32(offset, totalLength, true); offset += 4; // total length

        // Chunk 0: JSON
        view.setUint32(offset, jsonPadded.length, true); offset += 4; // chunk length
        view.setUint32(offset, 0x4E4F534A,        true); offset += 4; // "JSON"
        new Uint8Array(glb, offset).set(jsonPadded);

        // 10. BUFFER -> BASE64 em chunks
        let uint8 = new Uint8Array(glb);
        let b64 = "";
        const CHUNK = 8192;
        for (let i = 0; i < uint8.length; i += CHUNK)
            b64 += String.fromCharCode(...uint8.subarray(i, i + CHUNK));
        b64 = btoa(b64);

        callback({ success: true, data: b64, tamanho: uint8.length });

    } catch (e) {
        callback({ success: false, err: e.stack || e.message || String(e) });
    }
})();
"""
def converter():
    driver = criar_driver()
    try:
        driver.get(BLOCKBENCH_URL)
        aguardar_blockbench(driver)

        # Diagnóstico: mostra quais keys estão disponíveis no Blockbench carregado
        diag = driver.execute_async_script(JS_DIAGNOSTICO)
        print(f"    Formats : {diag.get('formatKeys')}")
        print(f"    Codecs  : {diag.get('codecKeys')}")
        print(f"    Project : {diag.get('projectType')} = {diag.get('projectVal')}")

        modelos  = [f for f in os.listdir(MODELOS_DIR)  if f.lower().endswith('.geo.json')]
        texturas = [f for f in os.listdir(TEXTURAS_DIR) if f.lower().endswith('.png')]

        if not modelos:
            print("[!] Nenhum arquivo .geo.json encontrado em:", MODELOS_DIR)
            return
        if not texturas:
            print("[!] Nenhuma textura .png encontrada em:", TEXTURAS_DIR)
            return

        total = len(modelos) * len(texturas)
        atual = 0

        for m_file in modelos:
            m_path = os.path.join(MODELOS_DIR, m_file)
            with open(m_path, 'r', encoding='utf-8') as f:
                # Valida o JSON antes de enviar — evita erros silenciosos no JS
                try:
                    model_obj = json.load(f)
                except json.JSONDecodeError as e:
                    print(f"[X] {m_file} não é um JSON válido: {e}")
                    continue
                model_json_str = json.dumps(model_obj)   # serialização limpa, sem escapes manuais

            for t_file in texturas:
                cor = os.path.splitext(t_file)[0]          # "red.png" → "red"
                nome_final = f"lowrider_{cor}.glb"
                atual += 1

                t_path = os.path.join(TEXTURAS_DIR, t_file)
                with open(t_path, "rb") as img:
                    tex_b64 = base64.b64encode(img.read()).decode('utf-8')

                print(f"[{atual}/{total}] Convertendo: {nome_final} ...", end=" ", flush=True)

                res = driver.execute_async_script(JS_CONVERSOR, model_json_str, tex_b64, cor)

                if res and res.get('success'):
                    glb_bytes = base64.b64decode(res['data'])
                    out_path  = os.path.join(OUTPUT_DIR, nome_final)
                    with open(out_path, "wb") as out:
                        out.write(glb_bytes)
                    print(f"OK ({len(glb_bytes) / 1024:.1f} KB)")
                else:
                    erro = res.get("err", "resposta nula") if res else "sem resposta do JS"
                    print(f"ERRO\n    Detalhe: {erro}")

        print(f"\n>>> Finalizado. Arquivos salvos em: {OUTPUT_DIR}")

    finally:
        driver.quit()


if __name__ == "__main__":
    converter()