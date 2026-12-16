#!/usr/bin/env python3
"""Publica no Instagram os itens da fila do dia (GitHub Actions, workflow publicar.yml).

Arquivos da fila (pasta fila/):
  AAAA-MM-DD.json        -> publica às 12:00 de Brasília (carrossel do dia)
  AAAA-MM-DD-HHMM.json   -> publica às HH:MM de Brasília (ex.: post de opinião 1800)
  conteúdo: {"pasta": "carrossel/x", "imagens": ["01.jpg", ...], "legenda": "..."}
  1 imagem = post de foto única; 2 a 20 = carrossel.

Travas (nunca publica duas vezes):
  - <item>.publicado.json existe -> pula
  - fila/NAO-PUBLICAR-AAAA-MM-DD (dia todo) ou <item>.NAO-PUBLICAR -> pula
  - mesma legenda já publicada nas últimas 20 h -> marca como publicado e pula
Se o horário do item ainda não chegou e falta menos de 5h40, espera; se falta mais, deixa para outra rodada.
Resultado: <item>.publicado.json (link) ou <item>.erro.txt.
"""
import glob, json, os, re, subprocess, sys, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

API = "https://graph.facebook.com/v27.0"
RAW = "https://raw.githubusercontent.com/GabrielExed/gabriel-financial-midia/main"
BRT = timezone(timedelta(hours=-3))
TOKEN = os.environ.get("IG_ACCESS_TOKEN", "")
IG = os.environ.get("IG_USER_ID", "")
ESPERA_MAX = timedelta(hours=5, minutes=40)


class Falha(Exception):
    pass


def agora():
    return datetime.now(BRT)


def api(method, path, params):
    data = dict(params, access_token=TOKEN)
    url = f"{API}/{path}"
    body = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(data)
    else:
        body = urllib.parse.urlencode(data).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, method=method), timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        txt = e.read().decode(errors="replace")
        if TOKEN:
            txt = txt.replace(TOKEN, "***")
        raise Falha(f"API {method} {path.split('/')[-1]}: HTTP {e.code} {txt}")


def verificar():
    if not TOKEN:
        raise Falha("segredo IG_ACCESS_TOKEN não configurado no repositório")
    d = api("GET", IG, {"fields": "username"})
    res = {"ok": True, "username": d.get("username"), "quando": agora().strftime("%d/%m/%Y %H:%M")}
    json.dump(res, open("fila/verificacao.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("TOKEN OK:", res)


def itens_do_dia(dia):
    out = []
    for f in sorted(glob.glob(f"fila/{dia}*.json")):
        m = re.fullmatch(rf"fila/{dia}(?:-(\d{{2}})(\d{{2}}))?\.json", f)
        if not m:
            continue  # ignora .publicado.json etc.
        hh, mm = (int(m.group(1)), int(m.group(2))) if m.group(1) else (12, 0)
        quando = datetime.strptime(dia, "%Y-%m-%d").replace(hour=hh, minute=mm, tzinfo=BRT)
        out.append((quando, f[:-5]))
    return sorted(out)


def esperar_imagem(u):
    for _ in range(12):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, method="HEAD"), timeout=30) as r:
                if r.status == 200:
                    return
        except Exception:
            pass
        time.sleep(10)
    raise Falha(f"imagem não ficou pública: {u}")


def esperar_container(cid):
    st = {}
    for _ in range(12):
        st = api("GET", cid, {"fields": "status_code,status"})
        if st.get("status_code") == "FINISHED":
            return
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise Falha(f"container com erro: {st}")
        time.sleep(20)
    raise Falha(f"container não ficou pronto: {st}")


def travado(base, dia):
    """Olha o repositório REMOTO: uma trava criada depois do início desta rodada também vale."""
    try:
        subprocess.run(["git", "fetch", "-q", "origin", "main"], check=True, timeout=120)
    except Exception as e:
        raise Falha(f"não consegui conferir a trava no repositório ({e}); não publica por segurança")
    for f in (f"fila/NAO-PUBLICAR-{dia}", base + ".NAO-PUBLICAR", base + ".publicado.json"):
        if subprocess.run(["git", "cat-file", "-e", f"FETCH_HEAD:{f}"], capture_output=True).returncode == 0:
            print(f"{base}: trava encontrada no repositório ({f}); não publica.")
            return True
    return False


def publicar(base, dia):
    feito = base + ".publicado.json"
    item = json.load(open(base + ".json", encoding="utf-8"))
    pasta, imagens, legenda = item["pasta"], item["imagens"], item["legenda"].strip()
    if not 1 <= len(imagens) <= 20:
        raise Falha(f"{len(imagens)} imagens (precisa de 1 a 20)")
    urls = []
    for img in imagens:
        if not os.path.exists(os.path.join(pasta, img)):
            raise Falha(f"imagem faltando no repositório: {pasta}/{img}")
        urls.append(f"{RAW}/{urllib.parse.quote(pasta)}/{urllib.parse.quote(img)}")
    for u in urls:
        esperar_imagem(u)
    # Trava contra duplicado: mesma legenda nas últimas 20 h.
    limite = datetime.now(timezone.utc) - timedelta(hours=20)
    for m in api("GET", f"{IG}/media", {"fields": "caption,timestamp,permalink", "limit": "10"}).get("data", []):
        q = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        if q >= limite and (m.get("caption") or "").strip() == legenda:
            json.dump({"data": dia, "pasta": pasta, "link": m.get("permalink", ""),
                       "obs": "já estava publicado (trava de duplicado)"},
                      open(feito, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            print("JÁ PUBLICADO, não posta de novo:", m.get("permalink"))
            return
    if len(urls) == 1:
        cid = api("POST", f"{IG}/media", {"image_url": urls[0], "caption": legenda})["id"]
    else:
        filhos = [api("POST", f"{IG}/media", {"image_url": u, "is_carousel_item": "true"})["id"] for u in urls]
        cid = api("POST", f"{IG}/media", {"media_type": "CAROUSEL", "children": ",".join(filhos), "caption": legenda})["id"]
    esperar_container(cid)
    if os.path.exists(feito) or travado(base, dia):  # checagem final antes do botão
        print("Marcador apareceu durante o preparo; não publica.")
        return
    mid = api("POST", f"{IG}/media_publish", {"creation_id": cid})["id"]
    link = api("GET", mid, {"fields": "permalink"}).get("permalink", "")
    json.dump({"data": dia, "pasta": pasta, "media_id": mid, "link": link,
               "publicado_em": agora().strftime("%d/%m/%Y %H:%M")},
              open(feito, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("PUBLICADO:", base, link)


def main():
    os.makedirs("fila", exist_ok=True)
    if os.environ.get("VERIFICAR") == "true":
        return verificar()
    dia = (os.environ.get("DATA") or "").strip() or agora().strftime("%Y-%m-%d")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dia):
        raise Falha(f"data inválida: {dia!r}")
    if os.path.exists(f"fila/NAO-PUBLICAR-{dia}"):
        print(f"{dia}: marcado para NÃO publicar.")
        return
    erros = 0
    for quando, base in itens_do_dia(dia):
        if os.path.exists(base + ".publicado.json") or os.path.exists(base + ".NAO-PUBLICAR"):
            print("pula:", base)
            continue
        falta = quando - agora()
        # O cron do GitHub chega a atrasar horas. Rodada agendada não publica item com mais de 60 min de atraso
        # (o disparo pela fila e o botão Run workflow continuam valendo).
        if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and falta < -timedelta(minutes=60):
            print(f"{base}: rodada agendada atrasada ({quando:%H:%M}); não publica fora de hora.")
            continue
        if falta > ESPERA_MAX:
            print(f"{base}: horário {quando:%H:%M} longe demais; fica para outra rodada.")
            continue
        if falta.total_seconds() > 0:
            print(f"{base}: esperando até {quando:%H:%M}...")
            time.sleep(falta.total_seconds())
        if travado(base, dia):
            continue
        if not TOKEN or not IG:
            raise Falha("segredo IG_ACCESS_TOKEN não configurado no repositório")
        try:
            publicar(base, dia)
        except Falha as e:
            erros += 1
            with open(base + ".erro.txt", "a", encoding="utf-8") as f:
                f.write(f"{agora():%d/%m/%Y %H:%M} {e}\n")
            print("ERRO:", base, e)
    if erros:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Falha as e:
        with open("fila/erro-geral.txt", "a", encoding="utf-8") as f:
            f.write(f"{agora():%d/%m/%Y %H:%M} {e}\n")
        print("ERRO:", e)
        sys.exit(1)
