#!/usr/bin/env python3
"""Publica no Instagram o carrossel da fila do dia (fila/AAAA-MM-DD.json).

Roda no GitHub Actions (workflow publicar.yml). Só usa a biblioteca padrão.
- Sem fila/AAAA-MM-DD.json: não faz nada.
- Com fila/NAO-PUBLICAR-AAAA-MM-DD ou fila/AAAA-MM-DD.publicado.json: não faz nada.
- Sucesso: grava fila/AAAA-MM-DD.publicado.json com o link.
- Erro: grava fila/AAAA-MM-DD.erro.txt e termina com falha.
"""
import json, os, sys, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

API = "https://graph.facebook.com/v27.0"
RAW = "https://raw.githubusercontent.com/GabrielExed/gabriel-financial-midia/main"
BRT = timezone(timedelta(hours=-3))
TOKEN = os.environ.get("IG_ACCESS_TOKEN", "")
IG = os.environ.get("IG_USER_ID", "")
DATA = (os.environ.get("DATA") or "").strip() or datetime.now(BRT).strftime("%Y-%m-%d")


class Falha(Exception):
    pass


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
    res = {"ok": True, "username": d.get("username"), "quando": datetime.now(BRT).strftime("%d/%m/%Y %H:%M")}
    os.makedirs("fila", exist_ok=True)
    json.dump(res, open("fila/verificacao.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("TOKEN OK:", res)


def main():
    if os.environ.get("VERIFICAR") == "true":
        return verificar()
    if not __import__("re").fullmatch(r"\d{4}-\d{2}-\d{2}", DATA):
        raise Falha(f"data inválida: {DATA!r}")
    fila = f"fila/{DATA}.json"
    feito = f"fila/{DATA}.publicado.json"
    if not os.path.exists(fila):
        print(f"Nada na fila para {DATA}.")
        return
    if os.path.exists(f"fila/NAO-PUBLICAR-{DATA}"):
        print(f"{DATA}: marcado para NÃO publicar.")
        return
    if os.path.exists(feito):
        print(f"{DATA}: já publicado: {open(feito).read()}")
        return
    if not TOKEN or not IG:
        raise Falha("segredo IG_ACCESS_TOKEN não configurado no repositório")
    item = json.load(open(fila, encoding="utf-8"))
    pasta, imagens, legenda = item["pasta"], item["imagens"], item["legenda"]
    if not 2 <= len(imagens) <= 20:
        raise Falha(f"{len(imagens)} imagens (precisa de 2 a 20)")
    urls = []
    for img in imagens:
        if not os.path.exists(os.path.join(pasta, img)):
            raise Falha(f"imagem faltando no repositório: {pasta}/{img}")
        urls.append(f"{RAW}/{urllib.parse.quote(pasta)}/{urllib.parse.quote(img)}")
    for u in urls:
        for _ in range(12):
            try:
                with urllib.request.urlopen(urllib.request.Request(u, method="HEAD"), timeout=30) as r:
                    if r.status == 200:
                        break
            except Exception:
                pass
            time.sleep(10)
        else:
            raise Falha(f"imagem não ficou pública: {u}")
    # Trava contra post duplicado: se a mesma legenda já foi publicada nas últimas 20h, não publica.
    recentes = api("GET", f"{IG}/media", {"fields": "caption,timestamp,permalink", "limit": "10"}).get("data", [])
    limite = datetime.now(timezone.utc) - timedelta(hours=20)
    for m in recentes:
        quando = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        if quando >= limite and (m.get("caption") or "").strip() == legenda.strip():
            res = {"data": DATA, "pasta": pasta, "link": m.get("permalink", ""),
                   "obs": "já estava publicado (trava de duplicado); nada foi postado de novo"}
            json.dump(res, open(feito, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            print("JÁ PUBLICADO, não posta de novo:", m.get("permalink"))
            return
    filhos = [api("POST", f"{IG}/media", {"image_url": u, "is_carousel_item": "true"})["id"] for u in urls]
    car = api("POST", f"{IG}/media", {"media_type": "CAROUSEL", "children": ",".join(filhos), "caption": legenda})["id"]
    for _ in range(12):
        st = api("GET", car, {"fields": "status_code,status"})
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise Falha(f"container com erro: {st}")
        time.sleep(20)
    else:
        raise Falha(f"container não ficou pronto: {st}")
    mid = api("POST", f"{IG}/media_publish", {"creation_id": car})["id"]
    link = api("GET", mid, {"fields": "permalink"}).get("permalink", "")
    res = {"data": DATA, "pasta": pasta, "media_id": mid, "link": link,
           "publicado_em": datetime.now(BRT).strftime("%d/%m/%Y %H:%M")}
    json.dump(res, open(feito, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("PUBLICADO:", link)


if __name__ == "__main__":
    try:
        main()
    except Falha as e:
        os.makedirs("fila", exist_ok=True)
        with open(f"fila/{DATA}.erro.txt", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now(BRT).strftime('%d/%m/%Y %H:%M')} {e}\n")
        print("ERRO:", e)
        sys.exit(1)
