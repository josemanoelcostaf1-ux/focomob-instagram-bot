"""Baixa, pela API oficial, vídeos e capas dos Reels do próprio perfil (para repostar nas outras redes).
Uso: python baixar_acervo.py codigo=nome [codigo=nome ...]   (código = o trecho do link /reel/CODIGO/)
Nunca imprime token nem URLs assinadas (os registros do repositório são públicos)."""
import os
import pathlib
import sys

import requests

GRAPH = "https://graph.instagram.com/v21.0"
UID, TOKEN = os.environ["IG_USER_ID"], os.environ["IG_ACCESS_TOKEN"]
quero = dict(a.split("=", 1) for a in sys.argv[1:])
out = pathlib.Path("acervo")
out.mkdir(exist_ok=True)


def get(url, **params):
    r = requests.get(url, params=params or None, timeout=300)
    if not r.ok:
        sys.exit(f"falha HTTP {r.status_code}")
    return r


try:
    url, params = f"{GRAPH}/{UID}/media", {"fields": "permalink,media_url,thumbnail_url", "limit": 50, "access_token": TOKEN}
    while url and quero:
        page = get(url, **params).json()
        for m in page.get("data", []):
            code = m.get("permalink", "").rstrip("/").split("/")[-1]
            nome = quero.pop(code, None)
            if not nome:
                continue
            for campo, ext in (("media_url", "mp4"), ("thumbnail_url", "jpg")):
                if m.get(campo):
                    dados = get(m[campo]).content
                    (out / f"{nome}.{ext}").write_bytes(dados)
                    print(f"ok {nome}.{ext} {len(dados) / 1e6:.1f} MB")
                else:
                    print(f"SEM {campo}: {nome}")
        url, params = page.get("paging", {}).get("next"), {}
except requests.RequestException as e:
    sys.exit(f"falha de rede: {type(e).__name__}")
for code, nome in quero.items():
    print(f"NÃO ENCONTRADO: {nome} ({code})")
