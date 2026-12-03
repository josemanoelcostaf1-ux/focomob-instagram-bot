"""
Replica no YouTube (Shorts), TikTok e Perfil do Google os itens de queue.json, pela API do Buffer.
Roda depois do poster.py (Instagram) e não mexe nele.

Um item só sai nessas redes se tiver "approved": true E a lista "redes" (ex.: ["youtube", "tiktok", "google"]).
Itens antigos, aprovados só para o Instagram, não têm "redes" e por isso nunca são replicados sozinhos.

Campos opcionais do item:
  date_redes      data/hora própria para essas redes (útil para repostar o acervo); padrão: "date"
  titulo_youtube  título do Shorts (padrão: 1ª linha da legenda)
  legenda_youtube / legenda_tiktok / texto_google   texto próprio da rede (padrão: "caption")
  link_google     destino do botão "Saiba mais"
  ia              true quando o vídeo usa imagem/avatar gerado por IA (marca o aviso no YouTube e no TikTok)

Estado em state_redes.json. Precisa do secret BUFFER_API_KEY.
  python buffer_poster.py --canais   lista os canais conectados (não publica)
  DRY_RUN=1 python buffer_poster.py  mostra o que seria enviado (não chama a API)
"""
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import time

import requests

from poster import BRANCH, QUEUE_PATH, load, save, url

HERE = pathlib.Path(__file__).parent
STATE_PATH = HERE / "state_redes.json"
API = "https://api.buffer.com"
KEY = os.environ.get("BUFFER_API_KEY", "")
DRY = os.environ.get("DRY_RUN") == "1"
SITE = "https://focoener.com.br/focomob"
ANTECEDENCIA = datetime.timedelta(days=14)  # item futuro já fica agendado no Buffer, que publica na hora exata

SERVICOS = {"youtube": "youtube", "tiktok": "tiktok", "google": "googlebusiness"}
TIPOS = {"youtube": ("reel",), "tiktok": ("reel",), "google": ("reel", "image")}

CREATE = """
mutation Criar($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id status } }
    ... on NotFoundError { message }
    ... on UnauthorizedError { message }
    ... on UnexpectedError { message }
    ... on LimitReachedError { message }
    ... on InvalidInputError { message }
    ... on RestProxyError { message }
  }
}
"""
READ = "query Ler($input: PostInput!) { post(input: $input) { status error { message } externalLink } }"


class Recusado(Exception):
    """O Buffer respondeu que NÃO criou o post: pode tentar de novo sem risco de duplicar."""


def gql(query, variables=None):
    r = requests.post(API, json={"query": query, "variables": variables or {}},
                      headers={"Authorization": f"Bearer {KEY}"}, timeout=90)
    if 400 <= r.status_code < 500:
        raise Recusado(f"Buffer {r.status_code}: {r.text[:300]}")
    r.raise_for_status()
    body = r.json()
    if body.get("errors"):
        msg = "; ".join(e.get("message", "?") for e in body["errors"])
        if not body.get("data"):
            raise Recusado(msg)
        raise RuntimeError(msg)
    return body["data"]


def canais():
    orgs = gql("query { account { organizations { id name } } }")["account"]["organizations"]
    lista = []
    for org in orgs:
        q = "query C($input: ChannelsInput!) { channels(input: $input) { id name service isDisconnected } }"
        lista += gql(q, {"input": {"organizationId": org["id"]}})["channels"]
    return lista


def sem_hashtags(texto):
    texto = re.sub(r"(?<!\w)#\w+", "", texto)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", texto)).strip()


def cortar(texto, limite):
    return texto if len(texto) <= limite else texto[: limite - 1].rsplit(" ", 1)[0] + "…"


def montar(item, rede, channel_id):
    cap = item.get("caption", "")
    inp = {"channelId": channel_id, "schedulingType": "automatic", "mode": "shareNow", "needsApproval": False}
    quando = momento(item)
    if quando > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=2):
        inp["mode"] = "customScheduled"
        inp["dueAt"] = quando.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    ia = bool(item.get("ia"))
    if rede == "youtube":
        titulo = item.get("titulo_youtube") or (cap.strip().splitlines() or ["Focomob"])[0]
        inp["text"] = cortar(item.get("legenda_youtube", cap), 5000).replace("<", "").replace(">", "")
        inp["assets"] = [{"video": {"url": url(item["media"])}}]
        inp["metadata"] = {"youtube": {"title": cortar(titulo.replace("<", "").replace(">", ""), 100),
                                       "categoryId": "2", "privacy": "public", "madeForKids": False,
                                       "isAiGenerated": ia, "type": "short"}}
    elif rede == "tiktok":
        inp["text"] = cortar(item.get("legenda_tiktok", cap), 2200)
        inp["assets"] = [{"video": {"url": url(item["media"])}}]
        inp["metadata"] = {"tiktok": {"isAiGenerated": ia}}
    else:  # google: a postagem do Perfil aceita foto, não vídeo (Reels usa a capa)
        foto = item.get("cover") if item["type"] == "reel" else item.get("media")
        if not foto:
            raise Recusado("Perfil do Google precisa de foto: item sem capa")
        inp["text"] = cortar(item.get("texto_google") or sem_hashtags(cap), 1500)
        inp["assets"] = [{"image": {"url": url(foto)}}]
        inp["metadata"] = {"google": {"type": "whats_new", "detailsWhatsNew": {
            "button": "learn_more", "link": item.get("link_google", SITE)}}}
    return inp


def estado_remoto():
    try:
        subprocess.run(["git", "fetch", "-q", "origin", BRANCH], check=True, timeout=60, cwd=HERE)
        existe = subprocess.run(["git", "cat-file", "-e", f"origin/{BRANCH}:state_redes.json"], cwd=HERE, timeout=30)
        if existe.returncode:
            return {}
        out = subprocess.run(["git", "show", f"origin/{BRANCH}:state_redes.json"], check=True,
                             capture_output=True, timeout=30, cwd=HERE)
        return json.loads(out.stdout.decode("utf-8"))
    except Exception as e:
        print(f"[aviso] não consegui ler o estado remoto: {e}", file=sys.stderr)
        return None


def momento(item):
    return datetime.datetime.fromisoformat((item.get("date_redes") or item["date"]).replace("Z", "+00:00"))


def pendentes(queue, state, agora):
    for item in queue:
        if not item.get("approved"):
            continue
        quando = momento(item)
        if quando > agora + ANTECEDENCIA:
            continue
        for rede in item.get("redes", []):
            reg = state.get(item["id"], {}).get(rede, {})
            if reg.get("status") in ("sent", "error", "incerto"):
                continue
            if reg.get("post_id") and quando > agora:  # já agendado: só confere depois da hora (poupa a cota da API)
                continue
            yield item, rede


def conferir(reg, tentativas=30, espera=10):
    """Acompanha o post até sair ou falhar. Se continuar processando, a próxima execução confere de novo."""
    for _ in range(tentativas):
        post = gql(READ, {"input": {"id": reg["post_id"]}})["post"]
        reg["status"] = post["status"]
        if post["status"] == "sent":
            reg["link"] = post.get("externalLink")
            reg.pop("last_error", None)
            return
        if post["status"] == "error":
            reg["last_error"] = ((post.get("error") or {}).get("message") or "erro sem detalhe")[:500]
            raise RuntimeError(reg["last_error"])
        time.sleep(espera)


def main():
    if "--canais" in sys.argv:
        for c in canais():
            print(f"{c['service']:16} {c['name']}  {'(DESCONECTADO)' if c['isDisconnected'] else 'ok'}")
        return
    if not DRY and not KEY:
        print("BUFFER_API_KEY ainda não configurada nos secrets — nada a fazer.")
        return

    queue, state = load(QUEUE_PATH, []), load(STATE_PATH, {})
    fila = list(pendentes(queue, state, datetime.datetime.now(datetime.timezone.utc)))
    if not fila:
        print("Nada pendente para YouTube, TikTok ou Google.")
        return

    if DRY:
        for item, rede in fila:
            print(f"[dry-run] {item['id']} -> {rede}")
            if item["type"] in TIPOS.get(rede, ()):
                print(json.dumps(montar(item, rede, "CANAL"), ensure_ascii=False, indent=2))
            else:
                print(f"  tipo {item['type']} não vai para {rede}")
        return

    remoto = estado_remoto()
    if remoto is None:
        sys.exit("Estado remoto indisponível; não publiquei por segurança.")
    for item_id, redes in remoto.items():
        state.setdefault(item_id, {}).update(redes)
    fila = list(pendentes(queue, state, datetime.datetime.now(datetime.timezone.utc)))

    por_servico = {}
    if any(not state.get(i["id"], {}).get(r, {}).get("post_id") for i, r in fila):
        for c in canais():
            if not c["isDisconnected"]:
                por_servico.setdefault(c["service"], []).append(c["id"])

    errors = 0
    for item, rede in fila:
        nome = f"{item['id']} -> {rede}"
        reg = state.setdefault(item["id"], {}).setdefault(rede, {})
        try:
            if item["type"] not in TIPOS.get(rede, ()):
                raise Recusado(f"tipo {item['type']} não vai para {rede}")
            if not reg.get("post_id"):
                ids = por_servico.get(SERVICOS[rede], [])
                if len(ids) != 1:
                    raise Recusado(f"esperava 1 canal {rede} conectado no Buffer, há {len(ids)}")
                inp = montar(item, rede, ids[0])
                try:
                    res = gql(CREATE, {"input": inp})["createPost"]
                except Recusado:
                    raise
                except Exception:
                    # sem resposta clara: o post pode ter sido criado. Não repete sozinho.
                    reg["status"] = "incerto"
                    raise
                if res["__typename"] != "PostActionSuccess":
                    raise Recusado(f"{res['__typename']}: {res.get('message')}")
                reg.update(post_id=res["post"]["id"], status=res["post"]["status"],
                           enviado_em=datetime.datetime.now(datetime.timezone.utc).isoformat())
                save(STATE_PATH, state)  # grava o id já, para nunca criar o mesmo post duas vezes
            if momento(item) > datetime.datetime.now(datetime.timezone.utc):
                print(f"[agendado] {nome} para {momento(item).isoformat()}")
                save(STATE_PATH, state)
                continue
            conferir(reg)
            print(f"[{reg['status']}] {nome} {reg.get('link') or ''}")
        except Exception as e:
            errors += 1
            reg["last_error"] = str(e).replace(KEY, "***")[:500]
            print(f"[ERRO] {nome}: {reg['last_error']}", file=sys.stderr)
        save(STATE_PATH, state)
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
