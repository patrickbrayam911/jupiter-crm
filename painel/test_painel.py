#!/usr/bin/env python3
"""Testes offline do painel (biblioteca padrão, sem rede, sem Evolution de verdade).
A Evolution API é simulada no formato real da v2.3.8 e os dados vão para uma pasta
temporária: nada é lido nem gravado em painel/dados.
Rodar: python3 painel/test_painel.py"""
import base64, datetime, importlib.util, json, os, re, shutil, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.request, zipfile
from http.server import ThreadingHTTPServer

_spec = importlib.util.spec_from_file_location(
    "server", os.path.join(os.path.dirname(os.path.abspath(__file__)), "server.py"))
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)
srv.AUDITORIA_LINK = "https://maquina.exemplo.ts.net:8443/webhook/auditoria/"   # endereço fictício


class Base(unittest.TestCase):
    """Isola o estado global do servidor em uma pasta temporária a cada teste."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._orig = {n: getattr(srv, n) for n in ("ARQ_MSGS", "ARQ_LEADS", "ARQ_CONFIG", "ARQ_BLOQ", "ARQ_RASC", "DIR_ANEXOS", "evolution_request", "avisar", "fora_horario")}
        self.avisos = []
        srv.avisar = lambda titulo, texto: self.avisos.append(titulo)
        srv.fora_horario = lambda agora=None: None   # os testes de envio rodam em qualquer dia e hora   # nada de aviso de verdade na área de trabalho
        srv.ARQ_MSGS, srv.ARQ_LEADS, srv.ARQ_CONFIG, srv.ARQ_BLOQ, srv.ARQ_RASC = (
            os.path.join(self.tmp, n) for n in ("m.json", "l.json", "c.json", "b.json", "r.json"))
        srv.DIR_ANEXOS = os.path.join(self.tmp, "anexos")
        srv.leads.clear(); srv.mensagens.clear(); srv.whatsapp_envios_ativos.clear(); srv.bloqueados.clear()
        srv.rascunhos.clear()
        srv.config.clear(); srv.config.update(json.loads(json.dumps(srv.CONFIG_PADRAO)))
        srv.importar_envios_antigos.feito = False
        self.chamadas = []

    def tearDown(self):
        for n, v in self._orig.items():
            setattr(srv, n, v)

    def evolution(self, recentes=(), por_id=None, envio=None):   # where.key.* filtra recentes pelos campos dados
        """Simula a Evolution: findMessages sem where devolve `recentes` (mais novas primeiro);
        where.key.id devolve `por_id[id]`; where.key.remoteJid filtra `recentes`."""
        por_id = por_id or {}

        def falso(method, path, body=None, timeout=15):
            self.chamadas.append((path, body))
            if path.startswith("/instance/connectionState"):
                return {"instance": {"state": "open"}}
            if path.startswith("/chat/whatsappNumbers"):   # números terminados em 0 não têm WhatsApp
                return [{"number": x, "exists": not x.endswith("0"), "jid": f"{x}@s.whatsapp.net"} for x in body["numbers"]]
            if path.startswith(("/message/sendText", "/message/sendMedia")):
                return envio(body) if envio else {"key": {"id": f"K{len(self.chamadas)}"}, "status": "PENDING"}
            w = (body or {}).get("where")
            if w is None:
                return {"messages": {"records": list(recentes)}}
            k = w["key"]
            if "id" in k:
                return {"messages": {"records": [por_id[k["id"]]] if k["id"] in por_id else []}}
            return {"messages": {"records": [r for r in recentes if all(r["key"].get(c) == v for c, v in k.items())]}}
        srv.evolution_request = falso


def rec(id_, from_me, jid, ts, txt, alt=None, upd=()):
    """Registro de mensagem no formato da Evolution v2.3.8."""
    k = {"id": id_, "fromMe": from_me, "remoteJid": jid}
    if alt:
        k.update(remoteJidAlt=alt, addressingMode="lid")
    return {"key": k, "messageTimestamp": int(ts), "messageType": "conversation",
            "message": {"conversation": txt}, "MessageUpdate": [{"status": s} for s in upd]}


def lead(lid, status="novo", whatsapp=None, historico=None):
    """Cada lead com um número fictício próprio (A = 5548991112222, como antes; os outros variam)."""
    if whatsapp is None:
        whatsapp = "5548991112222" if lid == "A" else f"55489911{sum(map(ord, lid)) % 100000:05d}"
    return {"id": lid, "nome": f"Lead {lid}", "status": status, "whatsapp": whatsapp,
            "historico": historico or [], "obs": "", "buscas": []}


class Mensagens(Base):
    def setUp(self):
        super().setUp()
        self.t0 = time.time() - 300
        srv.leads["L1"] = lead("L1", "contatado")
        srv.mensagens["MSG1"] = {"id": "MSG1", "lead_id": "L1", "texto": "Oi!", "enviado_em": self.t0,
                                 "status": "SERVER_ACK", "status_em": self.t0, "chat_jid": None,
                                 "respostas": [], "verificado_em": 0}
        # o envio fica com o JID do telefone (sem nono dígito); a resposta chega com @lid
        self.enviado = rec("MSG1", True, "554891112222@s.whatsapp.net", self.t0, "Oi!", upd=("SERVER_ACK", "DELIVERY_ACK"))
        self.recentes = [
            rec("R1", False, "222222222222222@lid", self.t0 + 60, "Por favor, pare de me mandar mensagem", alt="554891112222@s.whatsapp.net"),
            rec("OUTRO", False, "333333333333333@lid", self.t0 + 50, "conversa pessoal", alt="554899990000@s.whatsapp.net"),
            rec("VELHA", False, "222222222222222@lid", self.t0 - 86400, "antiga", alt="554891112222@s.whatsapp.net"),
            self.enviado,
        ]
        self.evolution(self.recentes, {"MSG1": self.enviado})

    def test_resposta_com_lid_e_remote_jid_alt(self):
        srv.ciclo_mensagens(forcar=True)
        m = srv.mensagens["MSG1"]
        self.assertEqual(m["chat_jid"], "554891112222@s.whatsapp.net")
        self.assertEqual(m["chat_lid"], "222222222222222@lid")
        self.assertEqual(m["status"], "DELIVERY_ACK")
        self.assertEqual([r["id"] for r in m["respostas"]], ["R1"])   # nem a antiga nem a de outra conversa
        self.assertTrue(m.get("optout"))
        self.assertEqual(srv.leads["L1"]["status"], "respondeu")
        self.assertEqual(srv.lista_mensagens()[0]["rotulo"], "respondida")

    def test_resposta_automatica(self):
        """Saudação do WhatsApp Business não conta como resposta; a de gente conta e avisa."""
        alt, jid = "554891112222@s.whatsapp.net", "222222222222222@lid"
        self.recentes[0] = rec("A1", False, jid, self.t0 + 3, "Clínica X agradece seu contato. Como podemos ajudar?", alt=alt)
        srv.ciclo_mensagens(forcar=True)
        l = srv.leads["L1"]
        self.assertEqual(l["status"], "contatado")
        self.assertTrue(l["historico"][-1]["txt"].startswith("Resposta automática"))
        self.assertEqual((srv.respostas_para_tratar(), self.avisos), ([], []))
        self.assertEqual(srv.desempenho()["total"]["respondidas"], 0)
        self.assertNotEqual(srv.followup_bloqueio(l), "Este lead já respondeu.")   # segue elegível ao follow-up
        self.recentes.insert(0, rec("H1", False, jid, self.t0 + 3600, "Pode mandar sim, quanto custa?", alt=alt))
        srv.ciclo_mensagens(forcar=True)
        self.assertEqual(l["status"], "respondeu")
        self.assertEqual([r["resposta"] for r in srv.respostas_para_tratar()], ["Pode mandar sim, quanto custa?"])
        self.assertEqual(self.avisos, ["Resposta de Lead L1"])
        self.assertEqual(srv.followup_bloqueio(l), "O follow-up é só para leads em Contatado.")

    def test_eh_automatica(self):
        t = 1000
        casos = [("Clínica X agradece seu contato. Como podemos ajudar?", 3, True),
                 ("Olá! Seja bem-vindo à Barbearia Y", 7200, True),
                 ("Estamos fora do horário de atendimento", 400, True),
                 ("Oi", 2, True),                                   # segundos depois do envio: só máquina
                 ("Para de me mandar mensagem", 2, False),          # pedido de parar sempre conta
                 ("Agradecemos muito pela sua proposta, mas não precisamos", 15, False),
                 ("Quem é?", 120, False)]
        for texto, dt, esperado in casos:
            self.assertEqual(srv.eh_automatica({"t": t + dt, "texto": texto}, t), esperado, texto)

    def test_segundo_ciclo_nao_duplica(self):
        srv.ciclo_mensagens(forcar=True)
        n_hist = len(srv.leads["L1"]["historico"])
        srv.ciclo_mensagens(forcar=True)
        self.assertEqual(len(srv.mensagens["MSG1"]["respostas"]), 1)
        self.assertEqual(len(srv.leads["L1"]["historico"]), n_hist)

    def test_status_nao_regride(self):
        srv.mensagens["MSG1"]["status"] = "READ"
        srv.ciclo_mensagens(forcar=True)
        self.assertEqual(srv.mensagens["MSG1"]["status"], "READ")

    def test_nao_consulta_sem_necessidade(self):
        srv.ciclo_mensagens(forcar=True)
        n = len(self.chamadas)
        srv.ciclo_mensagens()                       # verificado agora há pouco
        self.assertEqual(len(self.chamadas), n)
        srv.mensagens.clear()
        srv.ciclo_mensagens(forcar=True)            # nada a acompanhar
        self.assertEqual(len(self.chamadas), n)

    def test_falha_de_rede_nao_derruba(self):
        def quebra(method, path, body=None, timeout=15):
            if path.startswith("/instance/connectionState"):
                return {"instance": {"state": "open"}}
            if body and body.get("where") is not None:
                raise srv.EvolutionTimeout("Evolution API não respondeu a tempo.")
            return {"messages": {"records": []}}
        srv.evolution_request = quebra
        srv.ciclo_mensagens(forcar=True)
        self.assertIn("erro_consulta", srv.mensagens["MSG1"])

    def test_importa_envio_anterior_a_aba(self):
        srv.leads["L2"] = lead("L2", "contatado", "5548993334444",
                               [{"t": self.t0 - 100, "tipo": "whatsapp", "txt": "Enviado pela Evolution API"}])
        srv.leads["L3"] = lead("L3", "contatado", "5548995556666",   # wa.me manual: fica fora
                               [{"t": self.t0, "tipo": "whatsapp", "txt": "Modelo: Primeiro contato"}])
        self.recentes.insert(0, rec("R2", False, "111111111111111@lid", self.t0 + 120, "Tenho interesse",
                                    alt="554893334444@s.whatsapp.net"))
        srv.ciclo_mensagens(forcar=True)
        imp = [m for m in srv.mensagens.values() if m["lead_id"] == "L2"]
        self.assertEqual(len(imp), 1)
        self.assertEqual(imp[0]["id"], "antigo-L2")
        self.assertEqual([r["id"] for r in imp[0]["respostas"]], ["R2"])
        self.assertEqual(srv.leads["L2"]["status"], "respondeu")
        self.assertFalse(any(m["lead_id"] == "L3" for m in srv.mensagens.values()))

    def test_mesmo_tel_e_optout(self):
        self.assertTrue(srv.mesmo_tel("5548991112222", "554891112222@s.whatsapp.net"))
        self.assertFalse(srv.mesmo_tel("5548991112222", "5511991112222"))
        self.assertFalse(srv.mesmo_tel("123@lid", "123@lid"))
        for txt, esperado in [("pare de me mandar mensagem", True), ("Não, obrigado", False), ("me remove da lista", True),
                              ("Não tenho interesse", False), ("não quero", True), ("não me incomode mais", True),
                              ("Quero saber o preço", False), ("Para quando seria?", False), ("ok, pode mandar", False),
                              ("Agradeço o atendimento e sinto muito de vc sair daqui", False), ("quero sair da lista", True),
                              ("me tira dessa lista", True), ("pode me sair", True), ("sair dessa lista", True)]:
            self.assertEqual(srv.eh_optout(txt), esperado, txt)


class ServidorHTTP(Base):
    """Sobe o handler real do painel numa porta temporária, com a Evolution simulada."""

    def setUp(self):
        super().setUp()
        for i in "ABCDE":
            srv.leads[i] = lead(i)
        self.modo = "ok"

        def envio(body):
            if self.modo == "timeout":
                raise srv.EvolutionTimeout("Evolution API não respondeu a tempo.")
            if self.modo == "sem_whatsapp":
                raise RuntimeError(srv.MSG_SEM_WHATSAPP)
            return {"key": {"id": f"K{len(self.chamadas)}"}, "status": "PENDING"}
        self.evolution(envio=envio)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        super().tearDown()

    def req(self, metodo, path, corpo=None, navegador=True):
        """navegador=True imita a página do painel (o navegador manda Sec-Fetch-Site sozinho)."""
        cab = {"Content-Type": "application/json"} | ({"Sec-Fetch-Site": "same-origin"} if navegador else {})
        r = urllib.request.Request(self.base + path, json.dumps(corpo).encode() if corpo is not None else None,
                                   cab, method=metodo)
        try:
            with urllib.request.urlopen(r) as f:
                return f.status, json.loads(f.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def envia(self, lid):
        return self.req("POST", "/api/whatsapp/enviar", {"lead_id": lid, "texto": "Oi", "confirmado": True})

    def passa_tempo(self, seg):
        for m in srv.mensagens.values():
            m["enviado_em"] -= seg


class SoNavegadorEnvia(ServidorHTTP):
    """Agente ou script (sem os cabeçalhos do navegador) não consegue enviar: só prepara rascunhos."""

    def test_sem_cabecalho_do_navegador_recusa(self):
        corpo = {"lead_id": "A", "texto": "Oi", "confirmado": True}
        c, r = self.req("POST", "/api/whatsapp/enviar", corpo, navegador=False)
        self.assertEqual(c, 403); self.assertIn("rascunhos", r["erro"])
        self.assertEqual(srv.mensagens, {})
        self.assertEqual(self.req("POST", "/api/whatsapp/enviar", corpo)[0], 200)

    def test_outro_site_nao_envia(self):
        r = urllib.request.Request(self.base + "/api/whatsapp/enviar",
                                   json.dumps({"lead_id": "A", "texto": "Oi", "confirmado": True}).encode(),
                                   {"Content-Type": "application/json", "Origin": "https://site-malicioso.example",
                                    "Sec-Fetch-Site": "cross-site"}, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(r)
        self.assertEqual(e.exception.code, 403)


class LimiteDiario(ServidorHTTP):
    """Limite, intervalo e envio incerto pela API HTTP real do painel."""

    def test_padrao_e_tetos(self):
        c, e = self.req("GET", "/api/envio")
        self.assertEqual((c, e["limite"], e["intervalo"], e["enviados_hoje"]), (200, 30, 30, 0))
        _, e = self.req("PUT", "/api/envio", {"limite": 999, "intervalo": 0})
        self.assertEqual((e["limite"], e["intervalo"]), (srv.LIMITE_MAX, srv.INTERVALO_MIN))
        c, _ = self.req("PUT", "/api/envio", {"limite": "x", "intervalo": 1})
        self.assertEqual(c, 400)

    def test_intervalo_e_limite(self):
        self.req("PUT", "/api/envio", {"limite": 2, "intervalo": 15})
        c, r = self.envia("A")
        self.assertEqual(c, 200); self.assertEqual(r["envio"]["enviados_hoje"], 1)
        c, r = self.envia("B")
        self.assertEqual(c, 429); self.assertIn("Aguarde", r["erro"])
        self.passa_tempo(20)
        self.assertEqual(self.envia("B")[0], 200)
        self.passa_tempo(20)
        c, r = self.envia("C")
        self.assertEqual(c, 429); self.assertIn("Limite de 2", r["erro"])

    def test_numero_repetido_nao_recebe_duas_vezes(self):
        srv.leads["B"]["whatsapp"] = srv.leads["A"]["whatsapp"]          # mesma empresa, dois cadastros
        self.assertEqual(self.envia("A")[0], 200)
        self.passa_tempo(60)
        c, r = self.envia("B")
        self.assertEqual(c, 409); self.assertIn("mesmo do lead", r["erro"])
        _, erro = srv.criar_rascunho("B", "Oi de novo", "primeiro")
        self.assertIn("mesmo do lead", erro)
        self.assertNotIn("B", [x["id"] for x in srv.candidatos("primeiro", 50)])
        self.assertIsNone(srv.criar_rascunho("B", "Respondendo", "resposta")[1])   # conversa segue livre

    def test_confere_whatsapp(self):
        srv.leads["B"].update(whatsapp="5548991110000")                         # não tem WhatsApp
        srv.leads["C"].update(whatsapp="", tel_digitos="554833331111", tel_tipo="fixo")   # fixo com WhatsApp Business
        srv.leads["D"].update(whatsapp="", tel_digitos="554833330000", tel_tipo="fixo")   # fixo sem WhatsApp
        self.assertEqual(self.req("GET", "/api/whatsapp/conferir", navegador=False)[1]["pendentes"], 5)
        c, r = self.req("POST", "/api/whatsapp/conferir", {}, navegador=False)
        self.assertEqual((c, r["conferidos"], r["sem_whatsapp"], r["recuperados"], r["pendentes"]), (200, 5, 1, 1, 0))
        self.assertEqual((srv.leads["C"]["whatsapp"], srv.leads["C"]["whatsapp_origem"]), ("554833331111", "verificado"))
        self.assertEqual(srv.leads["D"]["whatsapp"], "")
        _, erro = srv.criar_rascunho("B", "Oi B", "primeiro")
        self.assertIn("não tem WhatsApp", erro)
        ids = [x["id"] for x in srv.candidatos("primeiro", 50)]
        self.assertIn("C", ids); self.assertNotIn("B", ids)
        srv.leads["B"]["whatsapp"] = "5548991119999"                           # corrigiu o número: vale de novo
        self.assertIsNone(srv.pode_rascunho(srv.leads["B"], "primeiro"))
        # rascunho criado pela API confere antes, sem chamada extra para quem já foi conferido
        c, r = self.req("POST", "/api/rascunhos", {"itens": [{"lead_id": "E", "texto": "Oi E"}]}, navegador=False)
        self.assertEqual(c, 200)
        self.assertTrue(srv.leads["E"]["wa_check"]["existe"])

    def test_resposta_fora_do_limite(self):
        self.req("PUT", "/api/envio", {"limite": 1, "intervalo": 60})
        self.assertEqual(self.envia("A")[0], 200)                 # prospecção esgota o limite
        for lid in "BC":                                          # respostas saem na hora, sem limite nem intervalo
            r, erro = srv.criar_rascunho(lid, f"Respondendo {lid}", "resposta", None, "Perguntou", "agente")
            self.assertIsNone(erro)
            c, corpo = self.req("POST", f"/api/rascunhos/{r['id']}/enviar", {"confirmado": True})
            self.assertEqual(c, 200, corpo)
        _, e = self.req("GET", "/api/envio")
        self.assertEqual((e["enviados_hoje"], e["respostas_enviadas_hoje"], e["restante"]), (1, 2, 0))
        self.passa_tempo(120)
        c, r = self.envia("D")                                    # prospecção continua barrada
        self.assertEqual(c, 429); self.assertIn("Limite de 1", r["erro"])

    def test_anexo_em_resposta(self):
        b64 = lambda b: base64.b64encode(b).decode()
        pdf = b"%PDF-1.4 proposta de teste"
        r, _ = srv.criar_rascunho("B", "Segue a proposta", "resposta", None, "Pediu proposta", "agente")
        url = f"/api/rascunhos/{r['id']}/anexo"
        # o agente pode anexar (quem envia continua sendo a página); nome limpo, tipo pelos bytes
        c, x = self.req("POST", url, {"nome": "../pasta/Proposta X.PDF", "base64": "data:application/pdf;base64," + b64(pdf)}, navegador=False)
        self.assertEqual((c, x["anexo"]["nome"], x["anexo"]["ext"], x["anexo"]["tamanho"]), (200, "Proposta X.pdf", "pdf", len(pdf)))
        aid = x["anexo"]["id"]
        self.assertEqual(self.req("POST", url, {"nome": "virus.pdf", "base64": b64(b"MZ\x90\x00")})[0], 415)
        self.assertEqual(self.req("POST", url, {"nome": "x.pdf", "base64": "@@@"})[0], 400)
        ant, srv.ANEXO_MAX = srv.ANEXO_MAX, 10
        try:
            self.assertEqual(self.req("POST", url, {"nome": "x.pdf", "base64": b64(pdf)})[0], 413)
        finally:
            srv.ANEXO_MAX = ant
        self.assertEqual(srv.rascunhos[r["id"]]["anexo"]["id"], aid)          # erros não trocam o anexo
        with urllib.request.urlopen(self.base + f"/api/anexos/{aid}") as f:   # abrir para conferir
            self.assertEqual((f.headers["Content-Type"], f.read()), ("application/pdf", pdf))
        # enviar continua só pela página
        self.assertEqual(self.req("POST", f"/api/rascunhos/{r['id']}/enviar", {"confirmado": True}, navegador=False)[0], 403)
        c, corpo = self.req("POST", f"/api/rascunhos/{r['id']}/enviar", {"confirmado": True})
        self.assertEqual(c, 200, corpo)
        path, body = self.chamadas[-1]
        self.assertTrue(path.startswith("/message/sendMedia/"))
        self.assertEqual((body["mediatype"], body["mimetype"], body["fileName"], body["caption"], base64.b64decode(body["media"])),
                         ("document", "application/pdf", "Proposta X.pdf", "Segue a proposta", pdf))
        m = next(m for m in srv.mensagens.values() if m["lead_id"] == "B")
        self.assertEqual(m["anexo"]["nome"], "Proposta X.pdf")
        self.assertTrue(any("com o arquivo Proposta X.pdf" in e["txt"] for e in srv.leads["B"]["historico"]))
        self.assertEqual(self.req("GET", "/api/envio")[1]["enviados_hoje"], 0)  # resposta com arquivo não entra no limite
        with urllib.request.urlopen(self.base + f"/api/anexos/{aid}") as f:   # continua no histórico
            self.assertEqual(f.status, 200)
        # primeiro contato e follow-up não levam arquivo
        r2, _ = srv.criar_rascunho("C", "Oi C", "primeiro", None, "", "agente")
        c, x = self.req("POST", f"/api/rascunhos/{r2['id']}/anexo", {"nome": "a.pdf", "base64": b64(pdf)})
        self.assertEqual(c, 400); self.assertIn("só vai em resposta", x["erro"])
        c, x = self.req("POST", "/api/whatsapp/enviar", {"lead_id": "C", "texto": "Oi"})   # sem confirmar nada muda
        self.assertNotEqual(c, 200)
        # criar já com anexo; anexo ruim não deixa o rascunho
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
        c, x = self.req("POST", "/api/rascunhos", {"itens": [
            {"lead_id": "D", "tipo": "resposta", "texto": "Oi D, segue a foto", "anexo": {"nome": "foto.png", "base64": b64(png)}},
            {"lead_id": "E", "tipo": "resposta", "texto": "Oi E", "anexo": {"nome": "a.exe", "base64": b64(b"MZ")}}]}, navegador=False)
        self.assertEqual(x["criados"][0]["anexo"]["ext"], "png")
        self.assertEqual([e["lead_id"] for e in x["erros"]], ["E"])
        self.assertFalse(any(r["lead_id"] == "E" for r in srv.rascunhos.values()))
        # remover e descartar apagam o arquivo
        rd = x["criados"][0]
        arq = srv.caminho_anexo(rd["anexo"])
        self.assertTrue(os.path.exists(arq))
        c, x = self.req("DELETE", f"/api/rascunhos/{rd['id']}/anexo")
        self.assertEqual((c, x.get("anexo")), (200, None)); self.assertFalse(os.path.exists(arq))
        self.req("POST", f"/api/rascunhos/{rd['id']}/anexo", {"nome": "f.png", "base64": b64(png)})
        arq = srv.caminho_anexo(srv.rascunhos[rd["id"]]["anexo"])
        self.req("POST", f"/api/rascunhos/{rd['id']}/descartar")
        self.assertFalse(os.path.exists(arq))
        self.assertEqual(srv._texto_evo({"message": {"documentMessage": {"fileName": "contrato.pdf"}}}), "[arquivo: contrato.pdf]")

    def test_um_envio_por_vez(self):
        srv.whatsapp_envios_ativos.add("Z")
        c, r = self.envia("A")
        self.assertEqual(c, 409); self.assertIn("em andamento", r["erro"])

    def test_envio_incerto(self):
        self.modo = "timeout"
        c, r = self.envia("C")
        self.assertEqual(c, 504); self.assertTrue(r.get("incerto"))
        _, e = self.req("GET", "/api/envio")
        self.assertEqual(e["enviados_hoje"], 1)                   # conta no limite
        self.modo = "ok"; self.passa_tempo(20)
        c, r = self.envia("C")
        self.assertEqual(c, 409); self.assertIn("incerto", r["erro"])   # lead bloqueado
        inc = [m for m in self.req("GET", "/api/mensagens")[1] if m["rotulo"] == "incerta"]
        self.assertEqual(len(inc), 1)
        c, r = self.req("POST", f"/api/mensagens/{inc[0]['id']}/resolver", {"saiu": False})
        self.assertEqual((c, r["envio"]["enviados_hoje"]), (200, 0))
        self.assertEqual(self.envia("C")[0], 200)                 # liberado

    def test_incerto_que_saiu(self):
        self.modo = "timeout"; self.envia("D"); self.modo = "ok"
        inc = [m for m in self.req("GET", "/api/mensagens")[1] if m["rotulo"] == "incerta"][0]
        c, _ = self.req("POST", f"/api/mensagens/{inc['id']}/resolver", {"saiu": True})
        self.assertEqual(c, 200)
        self.assertEqual(srv.leads["D"]["status"], "contatado")
        self.assertEqual(self.req("POST", f"/api/mensagens/{inc['id']}/resolver", {"saiu": True})[0], 404)
        self.assertEqual(self.req("POST", "/api/mensagens/K1/resolver", {"saiu": False})[0], 404)


class LeadManual(ServidorHTTP):
    """POST /api/leads: cadastro manual."""

    def test_cria_lead_novo_elegivel_para_fila(self):
        c, l = self.req("POST", "/api/leads", {"nome": "Teste", "whatsapp": "(48) 99777-1234", "cidade": "Floripa", "uf": "sc"})
        self.assertEqual(c, 201)
        self.assertEqual((l["status"], l["whatsapp"], l["tel_tipo"], l["uf"]), ("novo", "5548997771234", "celular", "SC"))
        self.assertTrue(l["id"].startswith("manual-"))
        self.assertEqual(self.envia(l["id"])[0], 200)             # a fila consegue enviar para ele

    def test_valida_nome_e_numero(self):
        self.assertEqual(self.req("POST", "/api/leads", {"nome": "", "whatsapp": "48997771234"})[0], 400)
        self.assertEqual(self.req("POST", "/api/leads", {"nome": "X", "whatsapp": "123"})[0], 400)

    def test_numero_repetido_com_ou_sem_nono_digito(self):
        srv.leads["A"]["whatsapp"] = "5548991112222"
        c, r = self.req("POST", "/api/leads", {"nome": "Dup", "whatsapp": "+55 48 9111-2222"})
        self.assertEqual((c, r["lead_id"]), (409, "A"))


class BooleBase(ServidorHTTP):
    """Listener do BOOLE (172.30.0.1 em produção): aqui um ServidorBoole numa porta local temporária."""
    TOKEN = "t" * 64
    LINK = srv.AUDITORIA_LINK + "abc123"

    def setUp(self):
        super().setUp()
        self._tok = os.environ.get("BOOLE_TOKEN")
        os.environ["BOOLE_TOKEN"] = self.TOKEN
        self.boole = srv.ServidorBoole(("127.0.0.1", 0), srv.H)
        threading.Thread(target=self.boole.serve_forever, daemon=True).start()
        self.base_boole = f"http://127.0.0.1:{self.boole.server_address[1]}"

    def tearDown(self):
        self.boole.shutdown(); self.boole.server_close()
        if self._tok is None:
            os.environ.pop("BOOLE_TOKEN", None)
        else:
            os.environ["BOOLE_TOKEN"] = self._tok
        super().tearDown()

    def rb(self, metodo, path, corpo=None, token=TOKEN):
        cab = {"Content-Type": "application/json"} | ({"X-Boole-Token": token} if token is not None else {})
        r = urllib.request.Request(self.base_boole + path, json.dumps(corpo).encode() if corpo is not None else None,
                                   cab, method=metodo)
        try:
            with urllib.request.urlopen(r) as f:
                return f.status, json.loads(f.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def aud(self, **k):
        return {"auditoria": {"nota": 6.5, "link": self.LINK, "gerada_em": 1765900000, "resumo": "Sem site."} | k}



class Boole(BooleBase):
    def test_sem_token_ou_token_errado_401(self):
        for tok in (None, "", "errado", self.TOKEN[:-1]):
            self.assertEqual(self.rb("GET", "/api/leads", token=tok)[0], 401, tok)
        self.assertEqual(self.rb("PATCH", "/api/leads/A", self.aud(), token="x")[0], 401)
        self.assertNotIn("auditoria", srv.leads["A"])

    def test_sem_boole_token_no_ambiente_recusa_tudo(self):
        os.environ["BOOLE_TOKEN"] = ""
        self.assertEqual(self.rb("GET", "/api/leads", token="")[0], 401)

    def test_rotas_fora_da_lista_403(self):
        for metodo, path, corpo in [("POST", "/api/whatsapp/enviar", {"lead_id": "A", "texto": "Oi", "confirmado": True}),
                                    ("GET", "/api/rascunhos", None), ("POST", "/api/candidatos", {}),
                                    ("POST", "/api/rascunhos/gerar", {"tipo": "primeiro", "n": 1}),
                                    ("POST", "/api/rascunhos/", {"lead_id": "A", "texto": "Oi"}),
                                    ("GET", "/api/config", None), ("GET", "/api/agente", None),
                                    ("PUT", "/api/agente", {"ligado": True}), ("POST", "/api/rascunhos/x/enviar", {}),
                                    ("POST", "/api/leads/lote", {"ids": ["A"], "status": "fechado"}),
                                    ("POST", "/api/bloqueados", {"lead_id": "A"}), ("DELETE", "/api/leads/A", None),
                                    ("GET", "/", None), ("PUT", "/api/envio", {})]:
            self.assertEqual(self.rb(metodo, path, corpo)[0], 403, (metodo, path))
        self.assertEqual((srv.mensagens, srv.rascunhos), ({}, {}))
        self.assertEqual(srv.leads["A"]["status"], "novo")

    def test_rotas_liberadas(self):
        c, ls = self.rb("GET", "/api/leads")
        self.assertEqual((c, len(ls)), (200, 5))
        c, l = self.rb("GET", "/api/leads/A")
        self.assertEqual((c, l["id"]), (200, "A"))
        self.assertEqual(self.rb("GET", "/api/leads/nao-existe")[0], 404)
        c, l = self.rb("POST", "/api/leads", {"nome": "Landing", "whatsapp": "(48) 99777-1234", "origem": "landing"})
        self.assertEqual((c, l["origem"]), (201, "landing"))

    def test_candidatos_so_primeiro_e_ate_30(self):
        c, ls = self.rb("GET", "/api/candidatos?tipo=primeiro&n=3")
        self.assertEqual((c, len(ls)), (200, 3))
        self.assertEqual(self.rb("GET", "/api/candidatos")[0], 200)   # sem tipo vale primeiro
        self.assertEqual(self.rb("GET", "/api/candidatos?tipo=followup")[0], 403)
        self.assertEqual(self.rb("GET", "/api/candidatos?tipo=followup&tipo=primeiro")[0], 403)
        self.assertEqual(self.rb("GET", "/api/candidatos?tipo=primeiro", token="x")[0], 401)
        for i in range(40):
            srv.leads[f"N{i}"] = lead(f"N{i}", whatsapp=f"55489922{i:05d}")
        self.assertEqual(len(self.rb("GET", "/api/candidatos?tipo=primeiro&n=100")[1]), 30)
        self.assertEqual(len(self.req("GET", "/api/candidatos?tipo=primeiro&n=40")[1]), 40)   # no painel, como antes
        self.assertEqual(self.req("GET", "/api/candidatos?tipo=followup")[0], 200)

    def test_rascunho_pelo_boole(self):
        c, r = self.rb("POST", "/api/rascunhos", {"itens": [{"lead_id": "A", "texto": "Oi A", "origem": "painel"}]})
        self.assertEqual((c, r["erros"]), (200, []))
        self.assertEqual((r["criados"][0]["origem"], r["criados"][0]["tipo"]), ("boole", "primeiro"))
        self.assertEqual([(x["lead_id"], x["origem"]) for x in self.req("GET", "/api/rascunhos")[1]], [("A", "boole")])
        srv.leads["B"].update(status="respondeu", conversa_com="boole")
        c, r = self.rb("POST", "/api/rascunhos", {"lead_id": "B", "texto": "Oi B", "tipo": "resposta"})   # sem itens
        self.assertEqual((c, r["criados"][0]["origem"]), (200, "boole"))
        self.assertEqual(self.rb("POST", "/api/rascunhos", {"lead_id": "C", "texto": "Oi"}, token=None)[0], 401)
        # fora do BOOLE, ninguém se passa por ele
        _, r = self.req("POST", "/api/rascunhos", {"lead_id": "D", "texto": "Oi D", "origem": "boole"})
        self.assertEqual(r["criados"][0]["origem"], "agente")
        self.assertEqual(srv.mensagens, {})

    def test_rascunho_pelo_boole_recusas(self):
        ok = {"lead_id": "A", "texto": "Oi A"}
        anexo = {"nome": "a.pdf", "base64": "JVBERi0="}
        for corpo, codigo in [({"itens": [ok, {"lead_id": "B", "texto": "Oi B", "anexo": anexo}]}, 400),
                              ({"itens": [ok | {"tipo": "resposta", "anexo": None}]}, 400), (ok | {"anexo": anexo}, 400),
                              ({"itens": [ok], "anexo": anexo}, 400),
                              ({"itens": [ok, {"lead_id": "B", "texto": "Oi B", "tipo": "followup"}]}, 403),
                              ({"itens": [ok | {"tipo": "outro"}]}, 403), ({"itens": [ok] * 31}, 400),
                              ({"itens": []}, 400), ({"itens": [ok, "x"]}, 400), ({"itens": ok}, 400), ([ok], 400)]:
            self.assertEqual(self.rb("POST", "/api/rascunhos", corpo)[0], codigo, corpo)
            self.assertEqual(srv.rascunhos, {}, corpo)   # a chamada inteira é recusada
        self.assertFalse(os.path.exists(srv.DIR_ANEXOS))

    def test_rascunho_pelo_boole_passa_por_pode_rascunho(self):
        srv.leads["B"]["status"] = "contatado"
        srv.bloquear(srv.leads["C"]["whatsapp"], "Pediu para parar", srv.leads["C"])
        srv.leads["D"]["whatsapp"] = "5548991110000"   # a Evolution simulada diz que não tem WhatsApp
        c, r = self.rb("POST", "/api/rascunhos", {"itens": [{"lead_id": i, "texto": f"Oi {i}"} for i in "BCDX"]})
        self.assertEqual((c, r["criados"]), (400, []))
        erros = {e["lead_id"]: e["erro"] for e in r["erros"]}
        self.assertIn("só para leads em Novo", erros["B"]); self.assertIn("bloqueado", erros["C"])
        self.assertIn("não tem WhatsApp", erros["D"]); self.assertIn("não encontrado", erros["X"])

    def test_boole_nao_envia_nem_fingindo_ser_o_navegador(self):
        _, r = self.rb("POST", "/api/rascunhos", {"lead_id": "A", "texto": "Oi A"})
        rid = r["criados"][0]["id"]
        for metodo, path in [("POST", f"/api/rascunhos/{rid}/enviar"), ("POST", f"/api/rascunhos/{rid}/descartar"),
                             ("POST", f"/api/rascunhos/{rid}/anexo"), ("PATCH", f"/api/rascunhos/{rid}"),
                             ("POST", "/api/whatsapp/enviar"), ("POST", f"/api/rascunhos?x=/api/rascunhos/{rid}/enviar")]:
            q = urllib.request.Request(self.base_boole + path, json.dumps({"confirmado": True, "lead_id": "A", "texto": "Oi"}).encode(),
                                       {"Content-Type": "application/json", "X-Boole-Token": self.TOKEN,
                                        "Sec-Fetch-Site": "same-origin", "Origin": f"http://localhost:{srv.PORT}"}, method=metodo)
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(q)
            with e.exception:
                self.assertEqual(e.exception.code, 400 if "?" in path else 403, path)   # com ?, é só a criação (já pendente)
        self.assertEqual((srv.mensagens, srv.rascunhos[rid]["estado"]), ({}, "pendente"))
        self.assertFalse([p for p, _ in self.chamadas if p.startswith("/message/")])

    def test_patch_pelo_boole_so_aceita_auditoria(self):
        self.assertEqual(self.rb("PATCH", "/api/leads/A", {"status": "fechado"})[0], 403)
        self.assertEqual(self.rb("PATCH", "/api/leads/A", self.aud() | {"obs": "x"})[0], 403)
        self.assertEqual(srv.leads["A"]["status"], "novo")

    def test_auditoria_valida(self):
        c, l = self.rb("PATCH", "/api/leads/A", self.aud())
        self.assertEqual(c, 200)
        self.assertEqual(l["auditoria"], {"nota": 6.5, "link": self.LINK, "gerada_em": 1765900000, "resumo": "Sem site."})
        self.assertEqual(l["historico"][-1]["txt"], "Auditoria gerada: nota 6,5")
        c, l = self.rb("PATCH", "/api/leads/A", self.aud(nota=0, resumo=""))   # a mais recente substitui
        self.assertEqual((c, l["auditoria"]["nota"]), (200, 0.0))
        self.assertEqual(json.load(open(srv.ARQ_LEADS))["A"]["auditoria"]["nota"], 0.0)
        self.assertEqual(self.req("PATCH", "/api/leads/B", self.aud(nota=10))[0], 200)   # pela porta local também

    def test_auditoria_invalida_400(self):
        invalidos = [self.aud(nota=10.5), self.aud(nota=-1), self.aud(nota=6.55), self.aud(nota="7"), self.aud(nota=True),
                     self.aud(link="https://outro.site/webhook/auditoria/x"), self.aud(link="http" + srv.AUDITORIA_LINK[5:] + "x"),
                     self.aud(link=srv.AUDITORIA_LINK), self.aud(gerada_em=1765900000000), self.aud(gerada_em="ontem"),
                     self.aud(resumo="x" * 501), self.aud(extra=1), {"auditoria": "6.5"}]
        for corpo in invalidos:
            c, r = self.rb("PATCH", "/api/leads/A", corpo)
            self.assertEqual(c, 400, corpo); self.assertIn("auditoria", r["erro"])
        sem = dict(self.aud()["auditoria"]); del sem["link"]
        self.assertEqual(self.rb("PATCH", "/api/leads/A", {"auditoria": sem})[0], 400)
        self.assertNotIn("auditoria", srv.leads["A"])
        self.assertEqual(srv.leads["A"]["historico"], [])

    def test_auditoria_sem_endereco_configurado_400(self):
        antes, srv.AUDITORIA_LINK = srv.AUDITORIA_LINK, ""
        try:
            c, r = self.rb("PATCH", "/api/leads/A", self.aud())
            self.assertEqual(c, 400); self.assertIn("BOOLE_AUDITORIA_LINK", r["erro"])
            self.assertNotIn("auditoria", srv.leads["A"])
        finally:
            srv.AUDITORIA_LINK = antes

    def test_origem(self):
        c, l = self.req("POST", "/api/leads", {"nome": "Manual", "whatsapp": "(48) 99777-4321"})
        self.assertEqual((c, l["origem"]), (201, "scraping"))
        self.assertEqual(self.req("POST", "/api/leads", {"nome": "X", "whatsapp": "(48) 99777-5555", "origem": "insta"})[0], 400)


class AgenteBoole(BooleBase):
    """Agente qualificador do BOOLE: um agente por conversa, limites próprios e envio automático só de respostas."""

    def setUp(self):
        super().setUp()
        self._orig_estado = srv.evolution_estado
        self.t = t = time.time()
        srv.leads["A"].update(status="respondeu", conversa_com="boole", conversa_com_em=t - 3000)
        self.jid, self.alt = "999@lid", "5548991112222@s.whatsapp.net"
        self.recentes = [rec("L1", False, self.jid, t - 900, "Quanto fica um site?", self.alt),
                         rec("E1", True, self.jid, t - 2000, "Oi, vi o perfil de vocês", self.alt)]
        srv.mensagens["E1"] = {"id": "E1", "lead_id": "A", "texto": "Oi, vi o perfil de vocês", "enviado_em": t - 2000,
                               "status": "READ", "chat_jid": self.alt, "respostas": [{"id": "L1", "t": t - 900, "texto": "Quanto fica um site?"}],
                               "origem": "boole", "resposta": False, "followup": False}
        envio = srv.evolution_request
        self.evolution(recentes=self.recentes)
        falso = srv.evolution_request
        srv.evolution_request = lambda m, p, b=None, timeout=15: envio(m, p, b, timeout) if p.startswith(
            ("/message/sendText", "/instance")) else falso(m, p, b, timeout)

    def rascunho(self, lid="A", texto="Fica a partir de R$ 600. Quer que eu explique?", **k):
        c, r = self.rb("POST", "/api/rascunhos", {"itens": [{"lead_id": lid, "texto": texto, "tipo": "resposta"} | k]})
        return c, r

    def test_primeiro_contato_do_boole_entrega_a_conversa(self):
        srv.leads["B"]["status"] = "novo"
        _, r = self.rb("POST", "/api/rascunhos", {"lead_id": "B", "texto": "Oi B"})
        self.assertEqual(self.req("POST", f"/api/rascunhos/{r['criados'][0]['id']}/enviar", {"confirmado": True})[0], 200)
        m = next(m for m in srv.mensagens.values() if m["lead_id"] == "B")
        self.assertEqual((m["origem"], srv.leads["B"]["conversa_com"]), ("boole", "boole"))
        # primeiro contato do painel não muda nada
        _, r = self.req("POST", "/api/rascunhos", {"lead_id": "C", "texto": "Oi C", "origem": "painel"})
        self.req("POST", f"/api/rascunhos/{r['criados'][0]['id']}/enviar", {"confirmado": True})
        self.assertNotIn("conversa_com", srv.leads["C"])

    def test_lead_da_landing_entra_na_conversa_do_agente(self):
        c, l = self.rb("POST", "/api/leads", {"nome": "Clínica Teste", "whatsapp": "(48) 99999-0001", "origem": "landing"})
        self.assertEqual(c, 201)
        _, r = self.rascunho(l["id"], "Oi, tudo bem? Aqui é o Patrick, da ASTRO.")
        self.assertEqual(len(r["criados"]), 1)
        rid = r["criados"][0]["id"]
        self.ligado()
        srv.rascunhos[rid]["criado_em"] -= srv.AGENTE_ESPERA
        self.assertIsNone(srv.ciclo_agente())   # a primeira mensagem para a landing não sai sozinha
        self.assertEqual(self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True})[0], 200)
        self.assertEqual(srv.leads[l["id"]]["conversa_com"], "boole")
        self.assertTrue(any("pediu contato pela landing page" in h["txt"] for h in srv.leads[l["id"]]["historico"]))
        lead = srv.leads[l["id"]]
        self.assertEqual(srv.msgs_agente(l["id"], lead["conversa_com_em"]), 1)   # a mensagem da landing entra no limite
        # lead da landing que já recebeu mensagem e voltou para o Patrick não entra de novo
        srv.leads[l["id"]]["conversa_com"] = "patrick"
        self.assertIn("está com o Patrick", self.rascunho(l["id"])[1]["erros"][0]["erro"])

    def pede_landing(self, tel="(48) 99111-2222"):
        return self.rb("POST", "/api/leads", {"nome": "Outro nome", "whatsapp": tel, "origem": "landing", "obs": "Pediu a auditoria: link"})

    def test_descartado_que_pede_pela_landing_volta_para_novo(self):
        a = srv.leads["A"]
        a.update(status="descartado", whatsapp="5548991112222", origem="scraping", obs="Já tem site")
        srv.registrar(a, "whatsapp", "Enviado antes do descarte"); a["historico"][-1]["t"] -= 86400
        srv.mensagens["velha"] = {"id": "velha", "lead_id": "A", "enviado_em": time.time() - 86400, "origem": "boole", "resposta": True}
        srv.passar_conversa(a, "boole", "teste")
        c, r = self.pede_landing()
        self.assertEqual((c, r["lead_id"], r["reaberto"]), (409, "A", True))
        self.assertEqual((a["status"], a["conversa_com"], a["obs"]), ("novo", "patrick", "Já tem site"))
        self.assertTrue(any(h["txt"] == "Pediu a auditoria: link" for h in a["historico"]))
        self.assertNotIn("A", [x["id"] for x in srv.candidatos("primeiro", 100)])   # nada de contato frio
        _, r = self.rascunho("A"); self.assertEqual(len(r["criados"]), 1)
        rid = r["criados"][0]["id"]
        self.ligado(); srv.rascunhos[rid]["criado_em"] -= srv.AGENTE_ESPERA
        self.assertIsNone(srv.ciclo_agente())                                       # espera a aprovação
        srv.registrar(a, "whatsapp", "Enviado agora")
        self.assertFalse(srv.landing_inicial(a))                                    # um rascunho por pedido

    def test_aviso_quando_lead_da_base_pede_pela_landing(self):
        a = srv.leads["A"]; a.update(status="contatado", whatsapp="5548991112222", origem="scraping")
        a.pop("landing_aviso", None)
        ids = lambda: [p["lead_id"] for p in self.req("GET", "/api/pedidos-landing")[1]]
        self.assertEqual(ids(), [])
        pede = lambda: self.rb("POST", "/api/leads", {"nome": "X", "whatsapp": "48991112222", "origem": "landing",
                                                      "obs": "Pediu a auditoria pela landing page: " + self.LINK})
        self.assertEqual(pede()[0], 409)
        p = self.req("GET", "/api/pedidos-landing")[1][0]
        self.assertEqual((p["lead_id"], p["link"], a["status"]), ("A", self.LINK, "contatado"))
        self.assertTrue(any("pediu a análise pela landing" in x for x in srv.resumo_dia()["afazer"]))
        self.assertEqual(self.rb("POST", "/api/leads/A/landing-tratado", {})[0], 403)        # o BOOLE não apaga o aviso
        self.assertEqual(self.req("POST", "/api/leads/A/landing-tratado", {})[0], 200)
        self.assertEqual(ids(), []); self.assertEqual(self.req("POST", "/api/leads/A/landing-tratado", {})[0], 404)
        pede(); self.assertEqual(ids(), ["A"])
        srv.registrar(a, "whatsapp", "Enviado"); self.assertEqual(ids(), [])                 # mensagem enviada tira o aviso
        pede(); srv.bloquear("5548991112222", "Pediu para parar", a); self.assertEqual(ids(), [])
        a["landing_aviso"] = None; self.assertEqual(pede()[0], 409); self.assertIsNone(a["landing_aviso"])

    def test_aviso_do_reaberto_some_com_o_rascunho(self):
        srv.leads["A"].update(status="descartado", whatsapp="5548991112222")
        self.assertTrue(self.pede_landing()[1]["reaberto"])
        self.assertEqual([p["lead_id"] for p in srv.pedidos_landing()], ["A"])               # rascunho falhou: o aviso fica
        self.rascunho("A"); self.assertEqual(srv.pedidos_landing(), [])

    def test_landing_nao_reabre_bloqueado_fechado_nem_ativo(self):
        a = srv.leads["A"]; a.update(status="descartado", whatsapp="5548991112222", fechado=True)
        self.assertFalse(self.pede_landing()[1]["reaberto"]); a["fechado"] = False
        self.assertFalse(self.req("POST", "/api/leads", {"nome": "X", "whatsapp": "48991112222"})[1]["reaberto"])   # à mão
        a["status"] = "contatado"
        self.assertFalse(self.pede_landing()[1]["reaberto"]); self.assertEqual(a["status"], "contatado")
        srv.bloquear("5548991112222", "Pediu para parar", a)
        self.assertEqual(self.pede_landing()[0], 409); self.assertEqual(a["status"], "descartado")

    def test_resposta_do_agente_so_na_conversa_dele(self):
        srv.leads["B"]["status"] = "respondeu"
        _, r = self.rascunho("B")
        self.assertIn("está com o Patrick", r["erros"][0]["erro"])
        _, r = self.req("POST", "/api/rascunhos", {"lead_id": "A", "texto": "Oi", "tipo": "resposta"}, navegador=False)
        self.assertIn("conversa com o agente do BOOLE", r["erros"][0]["erro"])   # o Claude local não atravessa
        c, r = self.rascunho()
        self.assertEqual((c, len(r["criados"])), (200, 1))
        self.assertEqual(self.req("GET", "/api/rascunhos")[1][0]["lead"]["conversa_com"], "boole")

    def test_le_conversa_com_autor_e_respostas_novas(self):
        _, r = self.rascunho()
        self.req("POST", f"/api/rascunhos/{r['criados'][0]['id']}/enviar", {"confirmado": True})
        mid = next(m["id"] for m in srv.mensagens.values() if m.get("resposta"))
        self.recentes.insert(0, rec(mid, True, self.jid, srv.mensagens[mid]["enviado_em"], "Fica a partir de R$ 600.", self.alt))
        c, conv = self.rb("GET", "/api/leads/A/conversa")
        self.assertEqual(c, 200)
        self.assertEqual([(x["de"], x["autor"]) for x in conv["mensagens"]],
                         [("voce", "boole"), ("lead", "lead"), ("voce", "boole")])
        self.assertEqual((conv["conversa_com"], conv["mensagens_agente"], conv["max_agente"]), ("boole", 1, 8))
        self.assertEqual(self.rb("GET", "/api/respostas?desde=0")[1], [])   # já respondida
        srv.mensagens[mid]["respostas"] = [{"id": "L9", "t": time.time() - 5, "texto": "Pode ser terça às 10h"}]
        srv.mensagens[mid]["enviado_em"] -= 120
        _, rs = self.rb("GET", "/api/respostas?desde=0")
        self.assertEqual([(x["lead_id"], x["texto"], x["classe"], x["mensagens_agente"]) for x in rs],
                         [("A", "Pode ser terça às 10h", "outro", 1)])
        self.assertEqual(self.rb("GET", f"/api/respostas?desde={time.time()}")[1], [])
        self.assertEqual(self.rb("GET", "/api/respostas?desde=ontem")[0], 400)
        srv.leads["A"]["conversa_com"] = "patrick"
        self.assertEqual(self.rb("GET", "/api/respostas?desde=0")[1], [])   # só conversas do agente

    def test_boole_le_so_a_conversa_do_agente(self):
        self.recentes.append(rec("V1", True, self.jid, self.t - 86400 * 20, "Conversa antiga e pessoal", self.alt))
        self.recentes.append(rec("V2", False, self.jid, self.t - 86400 * 20 + 60, "Para de me mandar mensagem", self.alt))
        textos = lambda conv: [x["texto"] for x in conv["mensagens"]]
        _, conv = self.rb("GET", "/api/leads/A/conversa")
        self.assertEqual(textos(conv), ["Oi, vi o perfil de vocês", "Quanto fica um site?"])
        _, local = self.req("GET", "/api/leads/A/conversa")   # o Patrick vê tudo
        self.assertIn("Para de me mandar mensagem", textos(local))
        # depois que a conversa volta para o Patrick, o BOOLE não lê o que vem depois
        with srv.lock:
            srv.passar_conversa(srv.leads["A"], "patrick", "teste")
        self.recentes.insert(0, rec("D1", False, self.jid, time.time() + 600, "Dado novo para o Patrick", self.alt))
        _, conv = self.rb("GET", "/api/leads/A/conversa")
        self.assertNotIn("Dado novo para o Patrick", textos(conv))
        self.assertIn("Quanto fica um site?", textos(conv))
        # lead que nunca esteve com o agente: nada
        srv.leads["B"].pop("agente_desde", None)
        self.assertEqual(self.rb("GET", "/api/leads/B/conversa")[1]["mensagens"], [])
        # passar de novo ao agente (botão) abre a janela na última mensagem nossa
        self.req("PATCH", "/api/leads/A", {"conversa_com": "boole"})
        self.assertEqual(srv.leads["A"]["agente_desde"], srv.mensagens["E1"]["enviado_em"])

    def test_mensagem_escrita_no_celular_devolve_a_conversa(self):
        self.recentes.insert(0, rec("C1", True, self.jid, self.t - 60, "Oi, aqui é o Patrick", self.alt))
        _, conv = self.rb("GET", "/api/leads/A/conversa")
        self.assertEqual(conv["mensagens"][-1]["autor"], "patrick")
        self.assertEqual(srv.leads["A"]["conversa_com"], "patrick")
        self.assertEqual(self.rascunho()[1]["criados"], [])

    def test_resposta_pelo_painel_e_edicao_devolvem_ao_patrick(self):
        _, r = self.rascunho()
        rid = r["criados"][0]["id"]
        self.assertEqual(self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True, "texto": "Texto meu"})[0], 200)
        m = next(m for m in srv.mensagens.values() if m.get("resposta"))
        self.assertTrue(m["editado"])
        self.assertEqual(srv.autor_msg({"id": m["id"], "de": "voce"}), "patrick")
        self.assertEqual(srv.leads["A"]["conversa_com"], "boole")   # rascunho do agente editado não devolve
        # resposta escrita pelo Patrick na tela (origem painel) assume a conversa
        _, r = self.req("POST", "/api/rascunhos", {"lead_id": "A", "texto": "Sou eu mesmo", "tipo": "resposta", "origem": "painel"})
        self.assertEqual(self.req("POST", f"/api/rascunhos/{r['criados'][0]['id']}/enviar", {"confirmado": True})[0], 200)
        self.assertEqual(srv.leads["A"]["conversa_com"], "patrick")
        self.assertIn("você respondeu pelo painel", srv.leads["A"]["historico"][-1]["txt"])
        c, l = self.req("PATCH", "/api/leads/A", {"conversa_com": "boole"})
        self.assertEqual((c, l["conversa_com"]), (200, "boole"))
        c, l = self.req("PATCH", "/api/leads/A", {"conversa_com": "patrick"})
        self.assertEqual((c, l["conversa_com"]), (200, "patrick"))
        self.assertEqual(self.req("PATCH", "/api/leads/A", {"conversa_com": "outro"})[0], 400)
        self.assertEqual(self.rb("PATCH", "/api/leads/A", {"conversa_com": "boole"})[0], 403)   # só o Patrick devolve

    def test_limite_por_conversa_e_por_dia(self):
        for i in range(srv.AGENTE_MAX_CONVERSA):
            srv.mensagens[f"G{i}"] = {"id": f"G{i}", "lead_id": "A", "texto": "x", "enviado_em": self.t - 100 + i,
                                      "status": "READ", "respostas": [], "origem": "boole", "resposta": True}
        self.assertIn("8 mensagens", self.rascunho()[1]["erros"][0]["erro"])
        srv.leads["A"]["conversa_com_em"] = self.t   # conversa nova: conta de novo
        c, r = self.rascunho()
        self.assertEqual(len(r["criados"]), 1)
        for i in range(srv.AGENTE_LIMITE_DIA):
            srv.mensagens[f"H{i}"] = {"id": f"H{i}", "lead_id": "E", "texto": "x", "enviado_em": time.time(),
                                      "status": "READ", "respostas": [], "origem": "boole", "resposta": True}
        c, r = self.req("POST", f"/api/rascunhos/{r['criados'][0]['id']}/enviar", {"confirmado": True})
        self.assertEqual(c, 429)
        self.assertIn("20 respostas do agente", r["erro"])

    def test_rascunho_vence(self):
        self.assertIn("ISO-8601", self.rascunho(expira_em="amanhã")[1]["erros"][0]["erro"])
        self.assertIn("no futuro", self.rascunho(expira_em="2020-01-01T10:00:00-03:00")[1]["erros"][0]["erro"])
        fim = datetime.datetime.fromtimestamp(time.time() + 3600, datetime.timezone.utc).isoformat()
        _, r = self.rascunho(expira_em=fim)
        rid = r["criados"][0]["id"]
        self.assertAlmostEqual(srv.rascunhos[rid]["expira_em"], time.time() + 3600, delta=5)
        srv.rascunhos[rid]["expira_em"] = time.time() - 1
        self.assertEqual(self.req("GET", "/api/rascunhos")[1], [])
        self.assertEqual(srv.rascunhos[rid]["estado"], "vencido")
        c, r = self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True})
        self.assertEqual(c, 410)
        self.assertEqual(len(self.rascunho()[1]["criados"]), 1)   # vencido não segura a vaga do lead
        self.assertFalse(any(m.get("resposta") for m in srv.mensagens.values()))

    def test_qualificacao(self):
        q = {"classe": "quente", "motivo": "quer site até janeiro", "reuniao_em": "2026-12-21T10:00:00-03:00",
             "retorno_em": None, "fim": False, "t": int(time.time())}
        for ruim in ({"classe": "fervendo"}, q | {"motivo": "x" * 301}, q | {"fim": "sim"}, q | {"reuniao_em": "terça"},
                     q | {"outro": 1}, q | {"t": "hoje"}, "quente"):
            self.assertEqual(self.rb("PATCH", "/api/leads/A", {"qualificacao": ruim})[0], 400, ruim)
        self.assertEqual(self.rb("PATCH", "/api/leads/A", {"qualificacao": q, "status": "fechado"})[0], 403)
        self.assertEqual(self.rb("PATCH", "/api/leads/A", {})[0], 403)
        c, l = self.rb("PATCH", "/api/leads/A", {"qualificacao": q} | self.aud())
        self.assertEqual(c, 200)
        a = srv.leads["A"]
        self.assertEqual((a["status"], a["qualificacao"]["classe"], a["qualificacao"]["reuniao_em"]),
                         ("reuniao", "quente", "2026-12-21T10:00-03:00"))
        self.assertTrue(any("Reunião marcada pelo agente para 21/12 às 10h00" in h["txt"] for h in a["historico"]))
        self.assertIn("auditoria", a)
        q2 = q | {"classe": "morno", "reuniao_em": None, "retorno_em": "2027-01-10T09:00:00", "fim": True}
        self.rb("PATCH", "/api/leads/A", {"qualificacao": q2})
        self.assertEqual((a["status"], a["retorno"], a["conversa_com"]), ("reuniao", "2027-01-10", "patrick"))
        self.assertEqual(self.rb("PATCH", "/api/leads/A", {"qualificacao": q2})[0], 409)   # conversa já é do Patrick

    def test_fim_com_ultima_mensagem_pendente(self):
        q = {"classe": "quente", "motivo": "marcou reunião", "reuniao_em": None, "retorno_em": None, "fim": True}
        # 1) rascunho final aprovado: só depois dele a conversa volta para o Patrick
        _, r = self.rascunho(texto="Combinado! Fica marcado para segunda às 10h.")
        rid = r["criados"][0]["id"]
        self.assertEqual(self.rb("PATCH", "/api/leads/A", {"qualificacao": q})[0], 200)
        a = srv.leads["A"]
        self.assertEqual((a["conversa_com"], a["encerrar_apos"]), ("boole", rid))
        self.assertIn("encerrou", self.rascunho(texto="Mais uma")[1]["erros"][0]["erro"])   # nada novo depois do fim
        self.assertEqual(srv.respostas_boole(), [])
        self.assertEqual(self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True})[0], 200)
        self.assertEqual(a["conversa_com"], "patrick")
        self.assertNotIn("encerrar_apos", a)
        self.assertEqual(srv.mensagens[[k for k in srv.mensagens if k != "E1"][0]]["origem"], "boole")
        # 2) rascunho final descartado: a conversa também volta
        a.update(conversa_com="boole", conversa_com_em=time.time())
        _, r = self.rascunho(texto="Tudo bem, obrigado pelo retorno.")
        rid = r["criados"][0]["id"]
        self.rb("PATCH", "/api/leads/A", {"qualificacao": q})
        self.assertEqual(a["conversa_com"], "boole")
        self.req("POST", f"/api/rascunhos/{rid}/descartar")
        self.assertEqual(a["conversa_com"], "patrick")
        # 3) rascunho final vencido: também volta
        a.update(conversa_com="boole", conversa_com_em=time.time())
        _, r = self.rascunho(texto="Até mais.")
        rid = r["criados"][0]["id"]
        self.rb("PATCH", "/api/leads/A", {"qualificacao": q})
        srv.rascunhos[rid]["expira_em"] = time.time() - 1
        srv.vencer_rascunhos()
        self.assertEqual(a["conversa_com"], "patrick")

    def test_pediu_parar_bloqueia(self):
        self.rascunho()
        self.assertEqual(self.rb("PATCH", "/api/leads/A", {"pediu_parar": "sim"})[0], 400)
        c, _ = self.rb("PATCH", "/api/leads/A", {"pediu_parar": True})
        self.assertEqual(c, 200)
        a = srv.leads["A"]
        self.assertEqual((a["status"], a["conversa_com"]), ("descartado", "patrick"))
        self.assertTrue(srv.lead_bloqueado(a))
        self.assertIn("agente do BOOLE", a["obs"])
        self.assertEqual([r["estado"] for r in srv.rascunhos.values()], ["descartado"])
        self.assertEqual(srv.mensagens.keys(), {"E1"})

    def test_chave_do_automatico(self):
        self.assertEqual(self.req("PUT", "/api/agente", {"ligado": True}, navegador=False)[0], 403)
        c, r = self.req("PUT", "/api/agente", {"ligado": True})
        self.assertEqual(c, 409)
        self.assertIn("10 conversas", r["erro"])
        for i in range(srv.AGENTE_TESTE):
            srv.mensagens[f"T{i}"] = {"id": f"T{i}", "lead_id": f"X{i}", "texto": "x", "enviado_em": self.t - 86400 * 2,
                                      "status": "READ", "respostas": [], "origem": "boole", "resposta": True}
        c, r = self.req("PUT", "/api/agente", {"ligado": True})
        self.assertEqual((c, r["ligado"], r["conversas_teste"]), (200, True, 10))
        self.assertEqual(self.req("GET", "/api/agente")[1]["ligado"], True)
        self.assertEqual(self.req("PUT", "/api/agente", {"ligado": False})[1]["ligado"], False)

    def ligado(self):
        srv.config["agente_auto"] = {"ligado": True, "motivo": "", "em": 0}

    def test_envio_automatico(self):
        _, r = self.rascunho()
        rid = r["criados"][0]["id"]
        self.assertIsNone(srv.ciclo_agente())   # chave desligada
        self.ligado()
        self.assertIsNone(srv.ciclo_agente())   # rascunho recém-chegado: espera
        srv.rascunhos[rid]["criado_em"] -= srv.AGENTE_ESPERA
        self.assertEqual(srv.ciclo_agente(), rid)
        m = next(m for m in srv.mensagens.values() if m.get("resposta"))
        self.assertEqual((m["origem"], m["auto"], srv.rascunhos[rid]["estado"]), ("boole", True, "enviado"))
        self.assertIn("envio automático", srv.leads["A"]["historico"][-1]["txt"])
        self.assertEqual(srv.conversas_teste(), 0)   # envio automático não conta no teste

    def test_automatico_nao_envia_o_que_nao_deve(self):
        self.ligado()
        _, r = self.rascunho()
        rid = r["criados"][0]["id"]
        srv.rascunhos[rid]["criado_em"] -= srv.AGENTE_ESPERA
        srv.fora_horario = lambda agora=None: "domingo"
        self.assertIsNone(srv.ciclo_agente())
        srv.fora_horario = lambda agora=None: None
        self.recentes.insert(0, rec("C1", True, self.jid, self.t - 60, "Deixa comigo", self.alt))   # Patrick no celular
        self.assertIsNone(srv.ciclo_agente())
        self.assertEqual((srv.leads["A"]["conversa_com"], srv.rascunhos[rid]["estado"]), ("patrick", "pendente"))
        self.assertFalse(any(m.get("resposta") for m in srv.mensagens.values()))
        # rascunho primeiro do BOOLE nunca sai sozinho
        srv.leads["B"]["status"] = "novo"
        _, r = self.rb("POST", "/api/rascunhos", {"lead_id": "B", "texto": "Oi B"})
        srv.rascunhos[r["criados"][0]["id"]]["criado_em"] -= srv.AGENTE_ESPERA
        self.assertIsNone(srv.ciclo_agente())
        self.assertEqual(srv.mensagens.keys(), {"E1"})

    def test_automatico_desliga_sozinho(self):
        self.ligado()
        _, r = self.rascunho()
        srv.rascunhos[r["criados"][0]["id"]]["criado_em"] -= srv.AGENTE_ESPERA
        self.modo = "timeout"
        self.assertIsNone(srv.ciclo_agente())
        self.assertFalse(srv.config["agente_auto"]["ligado"])
        self.assertIn("Envio automático do agente desligado", self.avisos)
        self.assertEqual(srv.rascunhos[r["criados"][0]["id"]]["estado"], "incerto")
        # WhatsApp desconectado também desliga
        self.ligado()
        srv.mensagens.clear()
        srv.rascunhos.clear()
        _, r = self.rascunho()
        srv.rascunhos[r["criados"][0]["id"]]["criado_em"] -= srv.AGENTE_ESPERA
        srv.evolution_estado = lambda: {"conectado": False, "estado": "close"}
        try:
            self.assertIsNone(srv.ciclo_agente())
        finally:
            srv.evolution_estado = self._orig_estado
        self.assertFalse(srv.config["agente_auto"]["ligado"])
        self.assertIn("desconectado", srv.config["agente_auto"]["motivo"])


class PaginaSemErro(unittest.TestCase):
    """O JavaScript das páginas precisa ao menos compilar: um erro de sintaxe deixa o painel em branco."""

    def test_javascript_compila(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node não instalado")
        for pagina in ("index.html", "fila.html"):
            with open(os.path.join(srv.HERE, pagina), encoding="utf-8") as f:
                js = "\n".join(re.findall(r"<script>(.*?)</script>", f.read(), re.S))
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8") as tmp:
                tmp.write(js); tmp.flush()
                r = subprocess.run([node, "--check", tmp.name], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, pagina + ": " + r.stderr[:500])


class TelasBoole(BooleBase):
    """GET /api/boole: o que as telas Auditorias, Agente, Nichos e Posts mostram."""
    DADOS = {"auditorias": [{"lead_id": "A", "token": "tok1", "nome": "Antigo", "cidade": "X", "nota": 0, "completa": True, "t": 5,
                             "problemas": [{"titulo": "Só 21 avaliações no Google"}, {"titulo": "Só 1 avaliação no Google"}, {"titulo": "Sem site próprio"}]},
                            {"lead_id": None, "token": "tok2", "nome": "Teste", "cidade": "", "nota": 7.5, "completa": False, "t": 4, "problemas": []}],
             "conversas": [{"lead_id": "B", "classificacao": "quente", "motivo": "Tem pressa.", "fim": False, "t": 9,
                            "dados": {"ramo": "bar", "tem_site": False, "vezes": {"ramo": 1}, "orcamento": None},
                            "turnos": [{"t": 8, "lead": "Oi", "agente": "Olá", "rascunho_id": "r1", "erro": None}]}],
             "reunioes": [{"lead_id": "SUMIU", "inicio": 99, "estado": "confirmada", "google": False}], "agente_ligado": True,
             "ranking": [{"semana": "2026-12-21", "nicho": "Raro", "posicao": 1, "abordados": 2, "responderam": 2, "quentes_reuniao": 1,
                          "fechados": 1, "horas_resposta": None, "nota": 45.5},
                         {"semana": "2026-12-21", "nicho": "Comum", "posicao": 2, "abordados": 40, "responderam": 4, "quentes_reuniao": 1,
                          "fechados": 0, "horas_resposta": 3, "nota": 12}],
             "posts": [], "semana": {"auditorias": 1, "landing": 0}, "landing_total": 0, "landing_posts": 0}

    def setUp(self):
        super().setUp()
        self._consultar, self.consultas = srv.boole.consultar, 0

        def falso():
            self.consultas += 1
            return self.DADOS
        srv.boole.consultar = falso
        srv.boole.limpar_cache()

    def tearDown(self):
        srv.boole.consultar = self._consultar
        srv.boole.limpar_cache()
        super().tearDown()

    def test_cruza_com_os_leads_do_painel(self):
        srv.leads["A"]["status"] = "proposta"
        srv.rascunhos["r1"] = {"id": "r1", "estado": "pendente"}
        st, d = self.req("GET", "/api/boole")
        self.assertEqual(st, 200)
        a, teste = d["auditorias"]
        self.assertEqual((a["lead"]["status"], a["lead"]["nome"], a["nota"]), ("proposta", srv.leads["A"]["nome"], 0))
        self.assertEqual((teste["lead"], teste["nome"]), (None, "Teste"))
        c = d["conversas"][0]
        self.assertEqual(c["turnos"][0]["envio"], "pendente")
        self.assertEqual(c["coletado"], {"ramo": "bar", "tem_site": False})
        self.assertIsNone(d["reunioes"][0]["lead"])

    def test_problemas_contam_uma_vez_por_auditoria(self):
        self.assertEqual(dict(self.req("GET", "/api/boole")[1]["problemas"]),
                         {"Poucas avaliações no Google": 1, "Sem site próprio": 1})

    def test_amostra_pequena_nao_vira_foco(self):
        self.assertEqual(self.req("GET", "/api/boole")[1]["foco"], "Comum")

    def test_banco_fora_do_ar_503(self):
        def cai():
            raise srv.boole.Indisponivel("O banco do BOOLE não respondeu.")
        srv.boole.consultar = cai
        self.assertEqual(self.req("GET", "/api/boole"), (503, {"erro": "O banco do BOOLE não respondeu."}))

    def test_cache_evita_consultas_seguidas(self):
        self.req("GET", "/api/boole"); self.req("GET", "/api/boole")
        self.assertEqual(self.consultas, 1)

    def test_nao_sai_pelo_listener_do_boole(self):
        self.assertEqual(self.rb("GET", "/api/boole")[0], 403)
        self.assertEqual(self.consultas, 0)

    def test_link_so_quando_configurado(self):
        m = srv.boole.montar(self.DADOS, srv.leads, {}, "https://x/")
        self.assertEqual(m["auditorias"][0]["link"], "https://x/tok1")
        self.assertEqual(srv.boole.montar(self.DADOS, srv.leads, {})["auditorias"][0]["link"], "")


class MigracaoOrigem(Base):
    def test_leads_antigos_viram_scraping_sem_perder_dados(self):
        srv.leads["A"] = lead("A", status="respondeu", historico=[{"t": 1, "tipo": "nota", "txt": "oi"}])
        srv.leads["L"] = lead("L") | {"origem": "landing"}
        srv.leads["Z"] = lead("Z") | {"origem": "lixo"}
        antes = json.loads(json.dumps(srv.leads["A"]))
        srv.migrar_origem()
        self.assertEqual({k: l["origem"] for k, l in srv.leads.items()}, {"A": "scraping", "L": "landing", "Z": "scraping"})
        self.assertEqual({k: v for k, v in srv.leads["A"].items() if k != "origem"}, antes)

    def test_lead_novo_de_busca_vem_como_scraping(self):
        busca = {"id": "b1", "parametros": {"nichos": ["padaria"]}}
        ids = srv.mesclar_leads(busca, [{"place_id": "p1", "nome": "Padaria X", "endereco": "Rua 1"}])
        self.assertEqual(srv.leads[ids[0]]["origem"], "scraping")


class EdicaoLead(ServidorHTTP):
    """PATCH /api/leads/{id} com "dados": edição manual."""

    def edita(self, lid, dados):
        return self.req("PATCH", f"/api/leads/{lid}", {"dados": dados})

    def test_edita_e_registra_no_historico(self):
        c, l = self.edita("A", {"cidade": "Teste", "bairro": "Centro", "uf": "pr"})
        self.assertEqual(c, 200)
        self.assertEqual((l["cidade"], l["bairro"], l["uf"]), ("Teste", "Centro", "PR"))
        self.assertEqual(l["editados"], ["bairro", "cidade", "uf"])
        self.assertIn("Dados editados: bairro, cidade, UF", l["historico"][-1]["txt"])

    def test_sem_mudanca_nao_registra(self):
        n = len(srv.leads["A"]["historico"])
        self.assertEqual(self.edita("A", {"nome": "Lead A"})[0], 200)
        self.assertEqual(len(srv.leads["A"]["historico"]), n)

    def test_validacoes(self):
        self.assertEqual(self.edita("A", {"nome": "  "})[0], 400)
        self.assertEqual(self.edita("A", {"whatsapp": "123"})[0], 400)
        srv.leads["B"]["whatsapp"] = "5548993334444"
        c, r = self.edita("A", {"whatsapp": "(48) 9333-4444"})           # já é do B, sem nono dígito
        self.assertEqual((c, r["lead_id"]), (409, "B"))

    def test_troca_e_apaga_whatsapp(self):
        c, l = self.edita("A", {"whatsapp": "(41) 99888-7777"})
        self.assertEqual((c, l["whatsapp"], l["whatsapp_origem"]), (200, "5541998887777", "manual"))
        c, l = self.edita("A", {"whatsapp": ""})
        self.assertEqual((c, l["whatsapp"], l["whatsapp_origem"]), (200, "", ""))

    def test_busca_nova_nao_desfaz_edicao(self):
        self.edita("A", {"cidade": "Teste", "whatsapp": "(41) 99888-7777"})
        srv.mesclar_leads({"id": "b9", "parametros": {"nichos": ["x"]}},
                          [{"id": "A", "nome": "Lead A", "cidade": "Curitiba", "bairro": "Batel",
                            "whatsapp": "5541911112222", "whatsapp_origem": "telefone"}])
        l = srv.leads["A"]
        self.assertEqual((l["cidade"], l["whatsapp"], l["whatsapp_origem"]), ("Teste", "5541998887777", "manual"))
        self.assertEqual(l["bairro"], "Batel")                            # campo não editado segue a busca


class Bloqueio(ServidorHTTP):
    """Lista de bloqueio por telefone (quem pediu para não receber mensagens)."""

    def setUp(self):
        super().setUp()
        srv.leads["A"]["whatsapp"] = "5548991112222"
        srv.leads["B"]["whatsapp"] = "554891112222"            # mesmo número, sem o nono dígito
        srv.leads["C"].update(whatsapp="5548991112222", status="fechado")   # cliente: status não muda
        srv.leads["D"]["whatsapp"] = "5548993334444"
        srv.leads["E"]["whatsapp"] = "5548995556666"

    def bloqueia_a(self):
        return self.req("POST", "/api/bloqueados", {"lead_id": "A", "motivo": "Pediu para parar"})

    def test_bloqueia_todos_os_leads_do_numero(self):
        c, r = self.bloqueia_a()
        self.assertEqual(c, 200)
        self.assertEqual(r["bloqueio"]["chave"], "554891112222")
        self.assertEqual([srv.leads[i]["status"] for i in "ABC"], ["descartado", "descartado", "fechado"])
        self.assertIn("Pediu para parar", srv.leads["A"]["obs"])
        pub = {l["id"]: l["bloqueado"] for l in self.req("GET", "/api/leads")[1]}
        self.assertTrue(pub["A"] and pub["B"] and pub["C"] and not pub["D"])
        self.assertTrue(self.req("GET", "/api/leads/A")[1]["bloqueado"])

    def test_bloqueado_nunca_recebe(self):
        self.bloqueia_a()
        srv.leads["A"]["status"] = "novo"                     # mesmo que alguém volte o status
        c, r = self.envia("A")
        self.assertEqual(c, 403); self.assertIn("bloqueado", r["erro"])

    def test_nao_volta_por_cadastro_edicao_ou_busca(self):
        self.bloqueia_a()
        self.assertEqual(self.req("POST", "/api/leads", {"nome": "X", "whatsapp": "(48) 9111-2222"})[0], 409)
        self.assertEqual(self.req("PATCH", "/api/leads/D", {"dados": {"whatsapp": "48991112222"}})[0], 409)
        srv.mesclar_leads({"id": "b9", "parametros": {"nichos": ["x"]}},
                          [{"id": "NOVO", "nome": "Outro cadastro", "whatsapp": "5548991112222"}])
        self.assertEqual(srv.leads["NOVO"]["status"], "descartado")

    def test_desbloquear(self):
        self.bloqueia_a()
        _, lista = self.req("GET", "/api/bloqueados")
        self.assertEqual(len(lista), 1)
        self.assertEqual(self.req("DELETE", "/api/bloqueados/554891112222")[0], 200)
        self.assertFalse(self.req("GET", "/api/leads/A")[1]["bloqueado"])
        self.assertEqual(srv.leads["A"]["status"], "descartado")   # status não volta sozinho
        self.assertEqual(self.req("DELETE", "/api/bloqueados/554891112222")[0], 404)

    def test_telefone_invalido(self):
        self.assertEqual(self.req("POST", "/api/bloqueados", {"telefone": "123"})[0], 400)

    def test_migra_descartes_antigos(self):
        srv.leads["D"].update(status="descartado", whatsapp="5541997770000",
                              obs="Pediu para não receber mensagens (WhatsApp, 02/12/2026): “pare”")
        srv.config.pop("bloqueios_migrados", None)
        srv.migrar_bloqueios()
        self.assertTrue(srv.lead_bloqueado(srv.leads["D"]))
        self.assertFalse(srv.lead_bloqueado(srv.leads["E"]))
        # roda uma vez só: o desbloqueio feito pelo usuário não volta no próximo reinício
        self.assertEqual(self.req("DELETE", "/api/bloqueados/554197770000")[0], 200)
        srv.migrar_bloqueios()
        self.assertFalse(srv.lead_bloqueado(srv.leads["D"]))


class FiltroSemSite(Base):
    def setUp(self):
        super().setUp()
        self._orig.update(localizar=srv.localizar, rodar_job=srv.rodar_job, enriquecer=srv.enriquecer)
        srv.localizar = lambda *a: (-27.6, -48.5, None)
        srv.enriquecer = lambda l, redes: None
        linhas = [{"title": "Com site", "place_id": "p1", "website": "https://padaria.com.br"},
                  {"title": "Sem site", "place_id": "p2", "website": ""},
                  {"title": "Só Instagram", "place_id": "p3", "website": "https://instagram.com/salao"}]
        srv.rodar_job = lambda b, corpo, rotulo: [dict(r) for r in linhas]

    def busca(self, sem_site):
        b = {"id": "b1", "parametros": {"nichos": ["padaria"], "cidade": "Florianópolis", "uf": "SC", "bairro": "",
                                        "tamanho": "rapida", "redes": False, "sem_site": sem_site},
             "avisos": [], "lead_ids": []}
        srv.buscas["b1"] = b
        srv.executar(b)
        return b, sorted(srv.leads[i]["nome"] for i in b["lead_ids"])

    def test_sem_site_filtra_quem_tem_site_proprio(self):
        b, nomes = self.busca(True)
        self.assertEqual(nomes, ["Sem site", "Só Instagram"])
        self.assertTrue(any("1 empresas com site próprio" in a for a in b["avisos"]))

    def test_sem_filtro_traz_todos(self):
        _, nomes = self.busca(False)
        self.assertEqual(nomes, ["Com site", "Sem site", "Só Instagram"])

    def tearDown(self):
        srv.buscas.pop("b1", None)
        super().tearDown()


class MotorTravado(Base):
    """O motor desiste por inatividade e deixa o job em "working": o painel fica com o CSV parcial
    e reinicia o motor (docker simulado)."""

    class Relogio:
        def __init__(self):
            self.t = 1_000_000.0
        def time(self):
            return self.t
        def sleep(self, s):
            self.t += s

    def setUp(self):
        super().setUp()
        self._orig.update(req=srv.kit.req, time=srv.time)
        self._run = srv.subprocess.run
        self.relogio = srv.time = self.Relogio()
        self.docker, self.docker_ok = [], True
        def run(cmd, **kw):
            self.docker.append(cmd)
            return type("R", (), {"returncode": 0 if self.docker_ok else 1})()
        srv.subprocess.run = run

    def tearDown(self):
        srv.kit.req = self._orig.pop("req")
        srv.subprocess.run = self._run
        super().tearDown()

    def motor(self, status, linhas):
        """status(t, job) e linhas(t) dizem o estado do job no instante t (s desde a criação do 1º job)."""
        t0, self.jobs = self.relogio.t, []

        def req(method, path, body=None):
            t = self.relogio.t - t0
            if method == "POST":
                self.jobs.append(f"J{len(self.jobs) + 1}")
                return 201, json.dumps({"id": self.jobs[-1]}).encode()
            if method == "DELETE" or path == "/api/v1/jobs":
                return 200, b"[]"
            if path.endswith("/download"):
                csv_ = "title,place_id\n" + "".join(f"Escritorio {i},p{i}\n" for i in range(linhas(t)))
                return 200, csv_.encode()
            return 200, json.dumps({"Status": status(t, path.split("/")[4])}).encode()
        srv.kit.req = req

    def roda(self):
        b = {"id": "b1", "avisos": [], "jobs_motor": [], "parcial": 0}
        return b, srv.rodar_job(b, {"max_time": 900}, "Buscando")

    def test_parado_aproveita_o_parcial_e_reinicia(self):
        self.motor(lambda t, j: "working", lambda t: min(int(t // 20), 17))   # para de crescer em 17
        b, linhas = self.roda()
        self.assertEqual(len(linhas), 17)
        self.assertEqual(b["parcial"], 17)
        self.assertTrue(any("aproveitei os 17" in a and "Reiniciei o motor" in a for a in b["avisos"]))
        self.assertEqual(self.docker, [["docker", "restart", "gmaps-scraper"]])
        self.assertLess(self.relogio.t - 1_000_000, 900)   # não espera o tempo máximo inteiro

    def test_parado_sem_nada_vira_erro(self):
        self.motor(lambda t, j: "working", lambda t: 0)
        with self.assertRaisesRegex(RuntimeError, "sem trazer resultados. Reiniciei"):
            self.roda()

    def test_docker_falha_pede_restart_manual(self):
        self.docker_ok = False
        self.motor(lambda t, j: "working", lambda t: 5)
        b, linhas = self.roda()
        self.assertEqual(len(linhas), 5)
        self.assertTrue(any("Não consegui reiniciar" in a and "docker restart" in a for a in b["avisos"]))

    def test_busca_lenta_que_avanca_nao_e_cortada(self):
        self.motor(lambda t, j: "ok" if t > 1000 else "working", lambda t: int(t // 300))   # 1 linha a cada 5 min
        b, linhas = self.roda()
        self.assertEqual(len(linhas), 3)
        self.assertEqual(b["avisos"], [])
        self.assertEqual(self.docker, [])

    def test_fila_travada_reinicia_e_refaz_uma_vez(self):
        self.motor(lambda t, j: "pending" if j == "J1" else "ok", lambda t: 4)
        b, linhas = self.roda()
        self.assertEqual(len(linhas), 4)
        self.assertEqual(b["jobs_motor"], ["J2"])
        self.assertEqual(len(self.docker), 1)
        self.assertTrue(any("refiz a busca" in a for a in b["avisos"]))

    def test_fila_travada_de_novo_vira_erro(self):
        self.motor(lambda t, j: "pending", lambda t: 0)
        with self.assertRaisesRegex(RuntimeError, "fila dele travou"):
            self.roda()
        self.assertEqual(len(self.docker), 2)

    def test_recuperar_junta_jobs_sem_ir_ao_google(self):
        chamadas = []
        def req(method, path, body=None):
            chamadas.append((method, path))
            n = {"/api/v1/jobs/J1/download": 3, "/api/v1/jobs/J2/download": 4}[path]   # p0..p2 e p0..p3
            return 200, ("title,place_id\n" + "".join(f"E{i},p{i}\n" for i in range(n))).encode()
        srv.kit.req = req
        srv.enriquecer, srv.localizar = (lambda l, redes: None), None   # localizar não pode ser chamado
        b = {"id": "b9", "recuperar": True, "jobs_motor": ["J1", "J2"], "avisos": [], "lead_ids": [],
             "parametros": {"nichos": ["advogado"], "cidade": "Curitiba", "uf": "PR", "bairro": "Boqueirão",
                            "tamanho": "padrao", "redes": False, "sem_site": False}}
        srv.buscas["b9"] = b
        try:
            srv.executar(b)
        finally:
            srv.buscas.pop("b9", None)
        self.assertEqual(b["estado"], "concluida")
        self.assertEqual(len(b["lead_ids"]), 4)
        self.assertTrue(all(m == "GET" for m, _ in chamadas))
        self.assertTrue(any("Recuperado do motor: 4" in a for a in b["avisos"]))
        self.assertFalse(srv.resumo_busca(b)["recuperavel"])            # concluída: nada a recuperar
        b["estado"] = "erro"
        self.assertTrue(srv.resumo_busca(b)["recuperavel"])             # o botão "Recuperar resultados" aparece
        b["jobs_motor"] = []
        self.assertFalse(srv.resumo_busca(b)["recuperavel"])            # nunca passou pelo motor

    def test_concluida_normal(self):
        self.motor(lambda t, j: "ok" if t > 60 else "working", lambda t: 5)
        b, linhas = self.roda()
        self.assertEqual(len(linhas), 5)
        self.assertEqual(b["avisos"], [])


class Followup(ServidorHTTP):
    """Follow-up único: só para quem recebeu a 1ª mensagem pela fila há 3 a 14 dias e não respondeu."""
    DIA = 86400

    def fu(self, lid):
        return self.req("POST", "/api/whatsapp/enviar", {"lead_id": lid, "texto": "Oi de novo", "confirmado": True, "followup": True})

    def msg(self, lid, dias, **kw):
        srv.leads[lid]["status"] = "contatado"
        mid = f"M{lid}{len(srv.mensagens)}"
        srv.mensagens[mid] = {"id": mid, "lead_id": lid, "texto": "Oi", "enviado_em": time.time() - dias * self.DIA,
                              "status": "DELIVERY_ACK", "status_em": 0, "chat_jid": None, "respostas": [],
                              "verificado_em": 0} | kw

    def test_fluxo_completo(self):
        self.assertEqual(self.envia("A")[0], 200)
        c, r = self.fu("A")
        self.assertEqual(c, 400); self.assertIn("Ainda não passaram", r["erro"])
        _, f = self.req("GET", "/api/followup")
        self.assertEqual((f["prontos"], f["aguardando"]), ([], 1))

        self.passa_tempo(3 * self.DIA + 60)
        _, f = self.req("GET", "/api/followup")
        self.assertEqual([p["lead_id"] for p in f["prontos"]], ["A"])
        self.assertEqual(f["prontos"][0]["dias"], 3)
        c, r = self.fu("A")
        self.assertEqual(c, 200)
        self.assertEqual(srv.leads["A"]["status"], "contatado")   # continua Contatado
        self.assertEqual(srv.leads["A"]["historico"][-1]["txt"], "Follow-up enviado pela Evolution API")
        self.assertEqual(sum(1 for m in srv.mensagens.values() if m.get("followup")), 1)

        self.passa_tempo(3 * self.DIA)
        c, r = self.fu("A")
        self.assertEqual(c, 400); self.assertIn("já recebeu o follow-up", r["erro"])   # nunca um segundo
        self.assertEqual(self.req("GET", "/api/followup")[1]["prontos"], [])

    def test_quem_fica_de_fora(self):
        self.msg("A", 4)                                         # pronto
        self.msg("B", 4, respostas=[{"t": 1, "texto": "oi"}])    # respondeu
        self.msg("C", 15)                                        # esfriou: passou da janela de 14 dias
        self.msg("D", 4, status="ERROR")                         # a primeira deu erro
        self.msg("E", 4, incerto=True)                           # envio incerto não resolvido
        srv.leads["F"] = lead("F", "contatado")                  # contatado por wa.me: sem envio pela fila
        srv.leads["G"] = lead("G", "respondeu"); self.msg("G", 4); srv.leads["G"]["status"] = "reuniao"
        _, f = self.req("GET", "/api/followup")
        self.assertEqual([p["lead_id"] for p in f["prontos"]], ["A"])
        for lid, trecho in (("B", "já respondeu"), ("C", "esfriou"), ("D", "deu erro"), ("E", "incerto"),
                            ("F", "não recebeu a primeira"), ("G", "só para leads em Contatado")):
            c, r = self.fu(lid)
            self.assertEqual(c, 400, lid); self.assertIn(trecho, r["erro"], lid)

    def test_bloqueado_nao_recebe(self):
        self.msg("A", 4)
        srv.bloquear("5548991112222", "Pediu para parar", srv.leads["A"])
        self.assertEqual(self.fu("A")[0], 403)
        self.assertEqual(self.req("GET", "/api/followup")[1]["prontos"], [])

    def test_respeita_limite_e_intervalo(self):
        self.msg("A", 4); self.msg("B", 4)
        self.req("PUT", "/api/envio", {"limite": 1, "intervalo": 15})
        self.assertEqual(self.fu("A")[0], 200)
        c, r = self.fu("B")
        self.assertEqual(c, 429)

    def test_modelos_de_followup(self):
        srv.config["templates"] = [{"id": "apresentacao", "nome": "A", "texto": "x"},
                                   {"id": "followup", "nome": "Retomar", "texto": "y"}]
        srv.config.pop("followup_migrado", None)
        srv.migrar_followup()
        fus = [t["id"] for t in srv.config["templates"] if t.get("followup")]
        self.assertEqual(fus, ["followup", "followup_curto"])
        # se o usuário apagar o modelo novo, ele não volta
        srv.config["templates"] = [t for t in srv.config["templates"] if t["id"] != "followup_curto"]
        srv.migrar_followup()
        self.assertNotIn("followup_curto", [t["id"] for t in srv.config["templates"]])
        # a marca sobrevive ao salvar pela tela Modelos
        _, c = self.req("PUT", "/api/config", {"templates": srv.config["templates"], "padrao": "apresentacao"})
        self.assertEqual([t["followup"] for t in c["templates"]], [False, True])


class PrazoFollowup(Followup):
    """O follow-up vale até 14 dias: quem está perto do fim vem primeiro e entra no resumo."""

    def test_prazo_em_dias_uteis(self):
        t = lambda dia, hora=10: time.mktime((2026, 12, dia, hora, 0, 0, 0, 0, -1))
        p = srv.prazo_followup(t(1), t(12))          # 1ª mensagem ter 01/12, hoje sáb 12/12: vale até ter 15/12
        self.assertEqual((p["vence_dia"], p["vence_em"], p["uteis"], p["urgente"]), ("2026-12-15", 3, 2, True))
        p = srv.prazo_followup(t(8), t(12))          # vale até ter 22/12: 7 dias úteis (14 a 18, 21 e 22)
        self.assertEqual((p["vence_dia"], p["uteis"], p["urgente"]), ("2026-12-22", 7, False))
        self.assertEqual(srv.prazo_followup(t(1), t(16))["uteis"], 0)   # já venceu

    def test_ordem_e_resumo(self):
        self.msg("A", 4)
        self.msg("B", 12)          # perto do prazo
        self.msg("C", 16)          # perdeu o prazo nesta semana
        srv.criar_rascunho("A", "Oi A, retomando", "followup")
        _, f = self.req("GET", "/api/followup")
        self.assertEqual([p["lead_id"] for p in f["prontos"]], ["B", "A"])
        self.assertEqual(f["perdidos_semana"], 1)
        self.assertTrue(f["prontos"][0]["urgente"])
        srv.criar_rascunho("B", "Oi B, retomando", "followup")
        _, rs = self.req("GET", "/api/rascunhos")
        self.assertEqual([r["lead_id"] for r in rs], ["B", "A"])   # B foi criado depois, mas está perto do prazo
        self.assertTrue(rs[0]["prazo"]["urgente"])
        _, r = self.req("GET", "/api/resumo")
        self.assertEqual((r["followups_vencendo"], r["followups_perdidos_semana"]), (1, 1))
        self.assertTrue(any(x.startswith("Aprovar primeiro 1 follow-up") for x in r["afazer"]))
        _, c = self.req("GET", "/api/candidatos?tipo=followup")
        self.assertEqual(c, [])   # os dois já têm rascunho

    def test_resumo_sem_rascunho(self):
        self.msg("B", 12)
        _, r = self.req("GET", "/api/resumo")
        self.assertTrue(any("1 follow-up sem rascunho perde o prazo" in x for x in r["afazer"]))
        _, c = self.req("GET", "/api/candidatos?tipo=followup")
        self.assertIn("prazo até", c[0]["motivo"]); self.assertTrue(c[0]["urgente"])


class Pontuacao(ServidorHTTP):
    """Pontuação 0 a 100 com motivos; o nicho entra pela resposta real, suavizada."""

    def test_partes(self):
        l = lead("A") | {"site": "", "nota": 4.8, "avaliacoes": 250}
        pts, por = srv.pontuacao(l, {"geral": 0, "termos": {}})
        self.assertEqual(pts, 10 + 40 + 20 + 10 + 10)
        self.assertIn("Sem site próprio (+40)", por)
        l2 = lead("B", whatsapp="") | {"site": "https://instagram.com/b", "nota": 3.9, "avaliacoes": 4}
        self.assertEqual(srv.pontuacao(l2, {"geral": 0, "termos": {}})[0], 10 + 40 + 3 + 0)   # Instagram não é site
        l3 = lead("C") | {"site": "https://c.com.br", "fechado": True}
        self.assertEqual(srv.pontuacao(l3)[0], 0)

    def test_nicho_junta_buscas_e_suaviza(self):
        t0 = time.time() - 5 * 86400
        for i in range(20):   # 10 de advocacia (8 respondem) e 10 de barbearia (nenhuma responde)
            lid, adv = f"N{i}", i < 10
            srv.leads[lid] = lead(lid, "contatado") | {"nicho": "escritórios de advocacia" if adv and i % 2 else
                                                       "advogado, escritório de advocacia" if adv else "barbearias"}
            srv.mensagens[f"M{i}"] = {"id": f"M{i}", "lead_id": lid, "texto": "Oi", "enviado_em": t0, "status": "READ",
                                     "chat_jid": None, "respostas": [{"id": f"R{i}", "t": t0 + 3600, "texto": "Quanto custa?"}]
                                     if adv and i < 8 else []}
        taxas = srv.taxas_nicho()
        self.assertAlmostEqual(taxas["geral"], 0.4)
        novo_adv = lead("X") | {"site": "", "nicho": "escritório de advocacia"}
        novo_bar = lead("Y") | {"site": "", "nicho": "barbearia"}
        pa, ma = srv.pontuacao(novo_adv, taxas)
        pb, mb = srv.pontuacao(novo_bar, taxas)
        self.assertTrue(any("8 de 10" in m for m in ma))   # as duas buscas de advocacia somam
        self.assertGreater(pa, 70); self.assertLess(pb, 70)
        srv.NICHO_MIN, antes = 50, srv.NICHO_MIN
        try:
            self.assertEqual(srv.pontuacao(novo_adv, taxas)[0], 70)   # poucos dados: nicho não entra
        finally:
            srv.NICHO_MIN = antes

    def test_api(self):
        srv.leads["A"].update(site="", nota=5, avaliacoes=30)
        _, ls = self.req("GET", "/api/leads")
        a = next(l for l in ls if l["id"] == "A")
        self.assertEqual((a["score"], a["sem_site"]), (83, True))
        _, um = self.req("GET", "/api/leads/A")
        self.assertEqual(um["score"], 83); self.assertTrue(um["score_motivos"])
        _, c = self.req("GET", "/api/candidatos?tipo=primeiro&n=2")
        self.assertEqual(c[0]["id"], "A")


class Desempenho(ServidorHTTP):
    """Taxa de resposta: cada resposta conta só para o último envio antes dela."""
    DIA = 86400

    def msg(self, lid, dias, texto="Oi", **kw):
        mid = f"M{len(srv.mensagens)}"
        srv.mensagens[mid] = {"id": mid, "lead_id": lid, "texto": texto, "enviado_em": time.time() - dias * self.DIA,
                              "status": "DELIVERY_ACK", "status_em": 0, "chat_jid": None, "respostas": [],
                              "verificado_em": 0} | kw
        return srv.mensagens[mid]

    def resp(self, dias, texto="Tenho interesse", rid="R1"):
        return {"id": rid, "t": time.time() - dias * self.DIA, "texto": texto}

    def test_resposta_ao_followup_nao_conta_para_a_primeira(self):
        r = self.resp(1)
        self.msg("A", 5, respostas=[r])                 # a Evolution grava a resposta nas duas
        self.msg("A", 2, followup=True, respostas=[r])
        d = srv.desempenho(30)
        tipos = {l["nome"]: (l["enviadas"], l["respondidas"]) for l in d["por_tipo"]}
        self.assertEqual(tipos, {"Primeiro contato": (1, 0), "Follow-up": (1, 1)})
        self.assertEqual((d["total"]["enviadas"], d["total"]["respondidas"]), (2, 1))
        self.assertEqual((d["leads"]["enviadas"], d["leads"]["respondidas"]), (1, 1))

    def test_modelo_gravado_identificado_ou_desconhecido(self):
        srv.leads["A"].update(nome="Pizzaria Bella", cidade="Joinville", categoria="Pizzaria")
        tpl = next(t for t in srv.config["templates"] if t["id"] == "apresentacao")
        self.msg("A", 1, texto=srv._preenche(tpl["texto"], srv.leads["A"]) + " Abraço!")   # antigo, quase igual
        self.msg("B", 1, modelo="sem_site", modelo_nome="Nome antigo")                     # novo, com id
        self.msg("C", 1, texto="Texto todo escrito à mão, sem nada de modelo nenhum")
        self.msg("D", 1, modelo="apagado", modelo_nome="Modelo de teste")
        nomes = {l["nome"]: l["enviadas"] for l in srv.desempenho(30)["por_modelo"]}
        self.assertEqual(nomes, {"Primeiro contato": 1, "Para quem não tem site": 1,
                                 "Sem modelo identificado": 1, "Modelo de teste": 1})

    def test_periodo_incerto_optout_e_status(self):
        self.msg("A", 40, respostas=[self.resp(39)])        # fora dos 30 dias
        self.msg("B", 3, incerto=True)                      # incerto não resolvido: fora
        self.msg("C", 3, status="SERVER_ACK")               # só enviada
        self.msg("D", 3, status="READ")
        self.msg("E", 3, status="SERVER_ACK", respostas=[self.resp(2, "Pare de mandar mensagem", "R9")])
        srv.leads["E"]["categoria"] = "Dentista"
        t = srv.desempenho(30)["total"]
        self.assertEqual((t["enviadas"], t["entregues"], t["lidas"], t["respondidas"], t["optout"]), (3, 2, 2, 1, 1))
        self.assertEqual(srv.desempenho(0)["total"]["enviadas"], 4)
        cat = {l["nome"]: l["respondidas"] for l in srv.desempenho(30)["por_categoria"]}
        self.assertEqual(cat, {"Não informado": 0, "Dentista": 1})

    def test_rota_e_envio_grava_modelo(self):
        c, r = self.req("POST", "/api/whatsapp/enviar", {"lead_id": "A", "texto": "Oi", "confirmado": True, "modelo": "sem_site"})
        self.assertEqual(c, 200)
        m = next(iter(srv.mensagens.values()))
        self.assertEqual((m["modelo"], m["modelo_nome"]), ("sem_site", "Para quem não tem site"))
        c, d = self.req("GET", "/api/desempenho?dias=7")
        self.assertEqual((c, d["dias"], d["total"]["enviadas"], d["recentes"]), (200, 7, 1, 1))
        self.assertEqual(self.req("GET", "/api/desempenho?dias=x")[1]["dias"], 30)


class Rascunhos(ServidorHTTP):
    """O agente prepara rascunhos pela API; só a tela Aprovar (navegador) envia."""

    def cria(self, *itens):
        return self.req("POST", "/api/rascunhos", {"itens": list(itens)}, navegador=False)

    def test_agente_cria_mas_nao_envia(self):
        c, r = self.cria({"lead_id": "A", "texto": "Oi, Lead A!", "motivo": "Sem site, nota 4,9"})
        self.assertEqual(c, 200)
        rid = r["criados"][0]["id"]
        self.assertEqual(r["criados"][0]["estado"], "pendente")
        c, r = self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True}, navegador=False)
        self.assertEqual(c, 403)
        self.assertEqual((srv.mensagens, srv.rascunhos[rid]["estado"]), ({}, "pendente"))
        # a pessoa aprova na tela, editando o texto
        c, r = self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True, "texto": "Oi, Lead A! Tudo bem?"})
        self.assertEqual(c, 200)
        self.assertEqual(srv.rascunhos[rid]["estado"], "enviado")
        self.assertTrue(srv.rascunhos[rid]["editado"])
        self.assertEqual(next(iter(srv.mensagens.values()))["texto"], "Oi, Lead A! Tudo bem?")
        self.assertEqual(srv.leads["A"]["status"], "contatado")
        self.assertEqual(self.req("GET", "/api/rascunhos")[1], [])
        self.assertEqual(self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True})[0], 404)   # não reenvia

    def test_validacoes(self):
        srv.leads["B"]["status"] = "contatado"
        for i in "ABDE":
            srv.leads[i]["whatsapp"] = f"55489911100{ord(i)}"
        srv.leads["C"]["whatsapp"] = "5548991112222"
        srv.bloquear("5548991112222", "Pediu para parar", srv.leads["C"])   # só C tem esse número
        _, r = self.cria({"lead_id": "A", "texto": "Oi A"}, {"lead_id": "A", "texto": "Oi de novo"},
                         {"lead_id": "B", "texto": "Oi B"}, {"lead_id": "C", "texto": "Oi C"},
                         {"lead_id": "D", "texto": "Oi A"}, {"lead_id": "E", "texto": ""}, {"lead_id": "X", "texto": "Oi"})
        self.assertEqual([x["lead_id"] for x in r["criados"]], ["A"])
        erros = {e["lead_id"]: e["erro"] for e in r["erros"]}
        self.assertIn("Já existe um rascunho pendente", erros["A"])
        self.assertIn("só para leads em Novo", erros["B"])
        self.assertIn("bloqueado", erros["C"])
        self.assertIn("idêntico", erros["D"])
        self.assertIn("vazia", erros["E"])
        self.assertIn("não encontrado", erros["X"])

    def test_editar_e_descartar(self):
        _, r = self.cria({"lead_id": "A", "texto": "Oi"})
        rid = r["criados"][0]["id"]
        self.assertEqual(self.req("PATCH", f"/api/rascunhos/{rid}", {"texto": "Olá"})[1]["texto"], "Olá")
        self.assertEqual(self.req("POST", f"/api/rascunhos/{rid}/descartar", {}, navegador=False)[0], 200)
        self.assertEqual(srv.rascunhos[rid]["estado"], "descartado")
        self.assertEqual(srv.leads["A"]["status"], "novo")   # descartar o rascunho não mexe no lead
        self.assertEqual(self.cria({"lead_id": "A", "texto": "Oi"})[0], 200)   # pode preparar outro

    def test_rascunho_invalido_depois_de_criado(self):
        _, r = self.cria({"lead_id": "A", "texto": "Oi"})
        srv.leads["A"]["status"] = "descartado"
        self.assertIn("Novo", self.req("GET", "/api/rascunhos")[1][0]["invalido"])
        c, _ = self.req("POST", f"/api/rascunhos/{r['criados'][0]['id']}/enviar", {"confirmado": True})
        self.assertEqual(c, 400)
        self.assertEqual(srv.mensagens, {})

    def test_numero_sem_whatsapp(self):
        corpo = '{"status":400,"error":"Bad Request","response":{"message":[{"exists":false,"jid":"5548999990000@s.whatsapp.net","number":"5548999990000"}]}}'
        self.assertEqual(srv.erro_evolution(400, corpo), srv.MSG_SEM_WHATSAPP)
        self.assertEqual(srv.erro_evolution(500, "x"), "Evolution API retornou erro HTTP 500.")
        _, r = self.cria({"lead_id": "A", "texto": "Oi"})
        rid = r["criados"][0]["id"]
        self.modo = "sem_whatsapp"
        c, resp = self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True})
        self.assertEqual(c, 502); self.assertIn("não tem WhatsApp", resp["erro"])
        self.assertEqual(srv.mensagens, {})                                  # nada registrado
        self.assertEqual(self.req("GET", "/api/envio")[1]["enviados_hoje"], 0)   # não conta no limite
        self.assertEqual(srv.leads["A"]["status"], "novo")
        self.assertEqual((srv.rascunhos[rid]["estado"], srv.rascunhos[rid]["erro"]), ("pendente", srv.MSG_SEM_WHATSAPP))

    def test_envio_incerto(self):
        _, r = self.cria({"lead_id": "A", "texto": "Oi"})
        self.modo = "timeout"
        c, _ = self.req("POST", f"/api/rascunhos/{r['criados'][0]['id']}/enviar", {"confirmado": True})
        self.assertEqual(c, 504)
        self.assertEqual(srv.rascunhos[r["criados"][0]["id"]]["estado"], "incerto")

    def test_candidatos_e_gerar(self):
        srv.leads["A"].update(site="https://a.com.br", nota=5, avaliacoes=300, nome="Ateliê A", cidade="Joinville")
        srv.leads["B"].update(site="", nota=4.5, avaliacoes=10, nome="Barbearia B", cidade="Joinville")
        srv.leads["C"].update(site="https://instagram.com/c", nota=4.9, avaliacoes=80, nome="Café C", cidade="Joinville")
        for i in "DE":
            srv.leads[i]["status"] = "descartado"
        for i in "ABC":
            srv.leads[i]["whatsapp"] = f"55479911100{ord(i)}"
        _, cs = self.req("GET", "/api/candidatos?n=10", navegador=False)
        self.assertEqual([c["id"] for c in cs], ["C", "B", "A"])   # sem site (Instagram conta como sem site) primeiro
        self.assertEqual(cs[2]["motivo"], "Tem site · nota 5 (300 avaliações)")
        _, g = self.req("POST", "/api/rascunhos/gerar", {"n": 10}, navegador=False)
        por_lead = {r["lead_id"]: r for r in g["criados"]}
        self.assertEqual(set(por_lead), {"A", "B", "C"})
        self.assertNotEqual(por_lead["A"]["modelo"], "sem_site")   # quem tem site não recebe o texto de "sem site"
        self.assertIn("Ateliê A", por_lead["A"]["texto"])
        self.assertGreater(len({r["modelo"] for r in g["criados"]}), 1)   # alterna modelos
        self.assertEqual(self.req("GET", "/api/candidatos", navegador=False)[1], [])   # já têm rascunho

    def test_avaliar_site(self):
        paginas = {
            "https://ok.com.br": (200, "https://ok.com.br/", '<meta name="viewport" content="x"><a href="https://wa.me/554899">WhatsApp</a>'),
            "http://tema.com.br": (200, "http://tema.com.br/", "<h2>Case Studies</h2><p>A small river named Duden flows</p><a>Read More</a>"),
            "https://fora.com.br": (None, "", "Name or service not known"),
        }
        orig = srv._baixa_site
        srv._baixa_site = lambda url, timeout=12: paginas[url]
        try:
            ok = srv.avaliar_site("https://ok.com.br")
            self.assertEqual((ok["abre"], ok["problemas"]), (True, []))
            tema = srv.avaliar_site("http://tema.com.br")
            self.assertEqual(tema["modelo"], ["A small river named Duden", "Read More", "Case Studies"])
            self.assertEqual(len(tema["problemas"]), 4)   # texto do tema, sem WhatsApp, sem HTTPS, sem celular
            srv.leads["A"].update(site="https://fora.com.br", nota=0, avaliacoes=0)
            c, av = self.req("POST", "/api/leads/A/site", navegador=False)
            self.assertEqual((c, av["abre"]), (200, False))
            self.assertIn("Site não abre (+30)", srv.pontuacao(srv.leads["A"], {"geral": 0})[1])
            self.assertEqual(srv.motivo_lead(srv.leads["A"]), "Site não abre")
            srv.leads["B"].update(site="")
            self.assertEqual(self.req("POST", "/api/leads/B/site", navegador=False)[0], 400)
            srv.leads["C"].update(site="http://tema.com.br")
            srv.avaliar_sites_lote(5)
            for _ in range(50):
                if not srv.sites_estado["rodando"]:
                    break
                time.sleep(0.05)
            self.assertEqual(len(srv.leads["C"]["site_check"]["problemas"]), 4)
            self.assertEqual(self.req("GET", "/api/sites/avaliar", navegador=False)[1]["pendentes"], 0)
        finally:
            srv._baixa_site = orig

    def test_modelo_para_quem_tem_site(self):
        srv.leads["A"].update(site="https://a.com.br", nome="Ateliê A")
        srv.leads["B"].update(site="", nome="Barbearia B")
        for i in "CDE":
            srv.leads[i]["status"] = "descartado"
        tpls = [{"id": "sem_site_x", "nome": "Sem site", "texto": "{nome}, sem site"},
                {"id": "ia", "nome": "Atendimento IA", "texto": "{nome}, atendente com IA", "para": "com_site"}]
        _, c = self.req("PUT", "/api/config", {"templates": tpls, "padrao": "ia"})
        self.assertEqual([t["para"] for t in c["templates"]], ["sem_site", "com_site"])   # id antigo vira "sem_site"
        self.assertEqual([x["id"] for x in self.req("GET", "/api/candidatos?com_site=1", navegador=False)[1]], ["A"])
        _, g = self.req("POST", "/api/rascunhos/gerar", {"n": 10}, navegador=False)
        por_lead = {r["lead_id"]: r["modelo"] for r in g["criados"]}
        self.assertEqual(por_lead, {"A": "ia", "B": "sem_site_x"})

    def test_gerar_followup(self):
        srv.leads["A"]["status"] = "contatado"
        srv.mensagens["M1"] = {"id": "M1", "lead_id": "A", "texto": "Oi", "enviado_em": time.time() - 4 * 86400,
                               "status": "DELIVERY_ACK", "respostas": [], "chat_jid": None}
        _, g = self.req("POST", "/api/rascunhos/gerar", {"tipo": "followup"}, navegador=False)
        self.assertEqual([(r["lead_id"], r["tipo"]) for r in g["criados"]], [("A", "followup")])
        self.assertIn(g["criados"][0]["modelo"], ("followup", "followup_curto"))
        c, _ = self.req("POST", f"/api/rascunhos/{g['criados'][0]['id']}/enviar", {"confirmado": True})
        self.assertEqual(c, 200)
        self.assertTrue(any(m.get("followup") for m in srv.mensagens.values()))


class Agendas(ServidorHTTP):
    """Buscas que se repetem: entram na mesma fila sequencial, uma vez por dia marcado."""
    SEG_0905 = time.mktime((2026, 12, 7, 9, 5, 0, 0, 0, -1))   # segunda-feira

    def setUp(self):
        super().setUp()
        self._orig_ag = {n: getattr(srv, n) for n in ("DIR_BUSCAS",)}
        srv.DIR_BUSCAS = os.path.join(self.tmp, "buscas"); os.makedirs(srv.DIR_BUSCAS)
        self._buscas, self._fila = dict(srv.buscas), list(srv.fila)
        srv.buscas.clear(); srv.fila.clear()

    def tearDown(self):
        srv.buscas.clear(); srv.buscas.update(self._buscas); srv.fila[:] = self._fila
        for n, v in self._orig_ag.items():
            setattr(srv, n, v)
        super().tearDown()

    def agenda(self, **kw):
        return srv.criar_agenda({"nichos": "barbearia, salão", "cidade": "Joinville", "uf": "sc", "dias": [0], "hora": "09:00"} | kw)

    def test_validacoes(self):
        self.assertIn("dia", self.agenda(dias=[])[1])
        self.assertIn("Hora", self.agenda(hora="25:00")[1])
        self.assertIn("nicho", self.agenda(nichos="")[1])
        a, erro = self.agenda(tamanho="gigante")
        self.assertIsNone(erro)
        self.assertEqual((a["parametros"]["tamanho"], a["parametros"]["uf"], a["parametros"]["nichos"]), ("padrao", "SC", ["barbearia", "salão"]))

    def test_roda_uma_vez_no_dia_marcado(self):
        a, _ = self.agenda()
        self.assertEqual(srv.rodar_agendas(self.SEG_0905 - 6 * 60), [])        # 08:59: ainda não
        criadas = srv.rodar_agendas(self.SEG_0905)
        self.assertEqual([b["agenda_id"] for b in criadas], [a["id"]])
        self.assertEqual(srv.fila, [criadas[0]["id"]])
        self.assertEqual(srv.rodar_agendas(self.SEG_0905 + 3600), [])          # mesmo dia: não repete
        self.assertEqual(srv.rodar_agendas(self.SEG_0905 + 86400), [])         # terça: não é dia
        # na segunda seguinte a anterior ainda está na fila: não empilha
        self.assertEqual(srv.rodar_agendas(self.SEG_0905 + 7 * 86400), [])
        srv.buscas[criadas[0]["id"]]["estado"] = "concluida"
        self.assertEqual(len(srv.rodar_agendas(self.SEG_0905 + 14 * 86400)), 1)

    def test_pausada_nao_roda(self):
        a, _ = self.agenda()
        c, _ = self.req("PATCH", f"/api/agendas/{a['id']}", {"ativo": False}, navegador=False)
        self.assertEqual(c, 200)
        self.assertEqual(srv.rodar_agendas(self.SEG_0905), [])

    def test_api(self):
        c, a = self.req("POST", "/api/agendas", {"nichos": "academia", "cidade": "Joinville", "uf": "SC",
                                                 "dias": [0, 2, 4], "hora": "08:30", "tamanho": "rapida"}, navegador=False)
        self.assertEqual((c, a["dias"]), (201, [0, 2, 4]))
        self.assertEqual(len(self.req("GET", "/api/agendas")[1]), 1)
        self.assertEqual(self.req("DELETE", f"/api/agendas/{a['id']}")[0], 200)
        self.assertEqual(self.req("GET", "/api/agendas")[1], [])
        self.assertEqual(self.req("POST", "/api/agendas", {"nichos": "x"}, navegador=False)[0], 400)


class RespostasEResumo(ServidorHTTP):
    def test_classificar(self):
        casos = {
            "Para de me mandar mensagem": "parar", "Não tenho interesse, obrigado": "recusa", "Não, obrigado": "recusa", "Sem interesse": "recusa", "Me remove da lista": "parar",
            "Pode me ligar amanhã de manhã?": "reuniao", "Vamos marcar uma reunião": "reuniao",
            "Podemos conversar amanhã?": "reuniao",
            "Se quiser mandar algo aqui, amanhã mostro pro dono": "interesse",
            "Já temos site, feito por uma agência": "ja_tem", "Já tenho um, obrigado": "ja_tem",
            "Quanto custa?": "interesse", "Pode mandar sim": "interesse", "Tenho interesse": "interesse",
            "Quem fala?": "duvida", "Do que se trata": "duvida",
            "Bom dia": "outro", "👍": "outro", "Para que serve isso?": "duvida",
            # recusas educadas: descartar, sem bloquear
            "Bom dia, tudo certo e você ? Agradecemos o contato, infelizmente no momento não temos interesse.": "recusa",
            "No momento não estou precisando do seu serviço. Deus abençoe": "recusa",
            "Não precisamos, obrigado": "recusa", "Agradeço, mas não": "recusa",
            # já tem site, mas aceita ver: o que vem depois manda
            "boa tarde amigo!\njá tenho um site\nmas se quiser mandar um modelo, posso melhorar o meu": "interesse",
            "nao quero\npor favor": "parar",
        }
        for texto, esperado in casos.items():
            self.assertEqual(srv.classificar(texto)[0], esperado, texto)

    def resposta(self, lid, texto, status="respondeu", t=None):
        srv.leads[lid]["status"] = status
        srv.mensagens[f"M{lid}"] = {"id": f"M{lid}", "lead_id": lid, "texto": "Oi", "enviado_em": time.time() - 3600,
                                    "status": "READ", "chat_jid": None,
                                    "respostas": [{"id": f"R{lid}", "t": t or time.time() - 60, "texto": texto}]}

    def test_retorno_combinado(self):
        hoje = time.strftime("%Y-%m-%d")
        c, l = self.req("PATCH", "/api/leads/A", {"retorno": "31/12/2099", "retorno_nota": "vê na semana"})
        self.assertEqual((c, l["retorno"], l["retorno_nota"]), (200, "2099-12-31", "vê na semana"))
        self.assertEqual(self.req("GET", "/api/resumo")[1]["retornos"], [])               # ainda não chegou o dia
        self.assertEqual(self.req("PATCH", "/api/leads/A", {"retorno": "amanhã"})[0], 400)
        self.req("PATCH", "/api/leads/A", {"retorno": hoje, "retorno_nota": "vê na semana"})
        r = self.req("GET", "/api/resumo")[1]
        self.assertEqual([x["lead_id"] for x in r["retornos"]], ["A"])
        self.assertTrue(any("Retomar 1 conversa" in a and "vê na semana" in a for a in r["afazer"]))
        srv.leads["A"]["status"] = "respondeu"
        rid = srv.criar_rascunho("A", "Oi, conseguiu ver?", "resposta")[0]["id"]
        self.assertEqual(self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True})[0], 200)
        self.assertNotIn("retorno", srv.leads["A"])                                      # feito: sai sozinho
        self.req("PATCH", "/api/leads/B", {"retorno": hoje})
        self.assertEqual(self.req("PATCH", "/api/leads/B", {"retorno": ""})[1].get("retorno"), None)

    def test_proposta_enviada(self):
        srv.leads["A"]["status"] = "respondeu"
        c, l = self.req("PATCH", "/api/leads/A", {"proposta": {"valor": "1.200,00", "descricao": "Site Profissional"}})
        self.assertEqual((c, l["status"], l["proposta"]["valor"]), (200, "proposta", 120000))
        self.assertEqual(self.req("PATCH", "/api/leads/A", {"proposta": {"valor": "zero"}})[0], 400)
        r = self.req("GET", "/api/resumo")[1]
        self.assertEqual((r["propostas"]["n"], r["propostas"]["total"], r["propostas"]["paradas"]), (1, 120000, []))
        antiga = time.strftime("%Y-%m-%d", time.localtime(time.time() - 4 * 86400))
        self.req("PATCH", "/api/leads/A", {"proposta": {"valor": 1200, "descricao": "Site", "enviada_em": antiga}})
        r = self.req("GET", "/api/resumo")[1]
        self.assertEqual([x["lead_id"] for x in r["propostas"]["paradas"]], ["A"])
        self.assertTrue(any("Pedir retorno de 1 proposta" in a and "R$ 1.200,00" in a for a in r["afazer"]))
        self.resposta("A", "Vou ver com meu sócio", status="proposta")             # respondeu depois da proposta
        r = self.req("GET", "/api/resumo")[1]
        self.assertEqual(r["propostas"]["paradas"], [])
        self.assertIn("A", [x["lead_id"] for x in self.req("GET", "/api/respostas", navegador=False)[1]])
        self.assertEqual(self.req("PATCH", "/api/leads/A", {"proposta": None})[1].get("proposta"), None)

    def test_le_todas_as_mensagens_desde_o_envio(self):
        self.resposta("A", "nao quero")
        srv.mensagens["MA"]["respostas"].append({"id": "R2", "t": time.time() - 30, "texto": "por favor"})
        _, r = self.req("GET", "/api/respostas", navegador=False)
        self.assertEqual((r[0]["classe"], r[0]["resposta"]), ("parar", "nao quero\npor favor"))

    def test_respostas_para_tratar(self):
        self.resposta("A", "Quanto custa?")
        self.resposta("B", "Pare", t=time.time() - 30)
        self.resposta("C", "Vamos marcar", status="reuniao")      # já tratado
        self.resposta("D", "Quero sim", status="descartado")      # já tratado
        _, r = self.req("GET", "/api/respostas", navegador=False)
        self.assertEqual([(x["lead_id"], x["classe"], x["acao"], x["conversa_com"]) for x in r],
                         [("B", "parar", "bloquear", "patrick"), ("A", "interesse", "responder", "patrick")])
        self.assertEqual(srv.leads["B"]["status"], "respondeu")   # só sugere, não muda nada
        srv.registrar(srv.leads["A"], "whatsapp", "Respondi pelo celular")   # já respondida: sai da lista
        self.assertEqual([x["lead_id"] for x in self.req("GET", "/api/respostas", navegador=False)[1]], ["B"])
        self.resposta("E", "Posso pagar semana que vem?", status="fechado")   # cliente, conversa pelo painel
        srv.mensagens["ME"]["resposta"] = True
        self.assertIn("E", [x["lead_id"] for x in self.req("GET", "/api/respostas", navegador=False)[1]])

    def test_resumo(self):
        self.resposta("A", "Quanto custa?")
        self.resposta("B", "Pare")
        srv.criar_rascunho("C", "Oi C")
        _, r = self.req("GET", "/api/resumo", navegador=False)
        self.assertEqual((r["respostas_hoje"], r["para_tratar"], r["pediram_parar"], r["rascunhos_pendentes"]), (2, 2, 1, 1))
        self.assertIn("Bloquear 1 número", r["afazer"][0])
        self.assertTrue(any("Responder 1 lead" in x and "Lead A" in x for x in r["afazer"]))
        self.assertTrue(any("Aprovar 1 rascunho" in x for x in r["afazer"]))


class JaTratei(RespostasEResumo):
    """"Já tratei" tira a resposta da lista sem mudar o funil; mensagem nova do lead traz de volta."""

    def test_marca_e_volta_com_mensagem_nova(self):
        self.resposta("A", "Obrigada", status="fechado")
        srv.mensagens["MA"]["resposta"] = True
        self.resposta("B", "Bom dia")
        c, _ = self.req("POST", "/api/leads/A/tratada", {"nota": "só se despediu"}, navegador=False)
        self.assertEqual(c, 200)
        self.assertEqual([x["lead_id"] for x in self.req("GET", "/api/respostas")[1]], ["B"])
        self.assertEqual(srv.leads["A"]["status"], "fechado")   # o funil não muda
        self.assertEqual(srv.leads["A"]["historico"][-1]["txt"], "Resposta tratada: só se despediu")
        srv.mensagens["MA"]["respostas"].append({"id": "RA2", "t": time.time() - 5, "texto": "Quando vence?"})
        self.assertIn("A", [x["lead_id"] for x in self.req("GET", "/api/respostas")[1]])

    def test_pedido_de_parar_nao_some_sem_querer(self):
        self.resposta("A", "Para de me mandar mensagem")
        c, r = self.req("POST", "/api/leads/A/tratada", {})
        self.assertEqual(c, 400); self.assertIn("Bloqueie", r["erro"])
        self.assertEqual(self.req("POST", "/api/leads/A/tratada", {"forcar": True})[0], 200)
        self.assertEqual(self.req("GET", "/api/respostas")[1], [])

    def test_sem_resposta_ou_lead(self):
        self.assertEqual(self.req("POST", "/api/leads/A/tratada", {})[0], 400)
        self.assertEqual(self.req("POST", "/api/leads/NAO/tratada", {})[0], 404)
        self.resposta("A", "Valeu")
        self.req("POST", "/api/leads/A/tratada", {})
        self.assertEqual(srv.leads["A"]["historico"][-1]["txt"], "Resposta tratada (sem nada a responder)")


class HorarioComercial(ServidorHTTP):
    """Primeiro contato e follow-up fora do horário pedem confirmação extra; resposta sai livre."""

    def setUp(self):
        super().setUp()
        self.fora = "Hoje é sábado."
        srv.fora_horario = lambda agora=None: self.fora

    def test_regra(self):
        f = self._orig["fora_horario"]
        t = lambda dia, hora: time.mktime((2026, 12, dia, hora, 0, 0, 0, 0, -1))
        self.assertIsNone(f(t(14, 10)))              # segunda, 10h
        self.assertIn("sábado", f(t(12, 10)))
        self.assertIn("domingo", f(t(13, 10)))
        self.assertIn("horário comercial", f(t(14, 8)))
        self.assertIn("horário comercial", f(t(14, 18)))
        self.assertIsNone(f(t(18, 17)))              # sexta, 17h

    def test_horario_configuravel(self):
        f = self._orig["fora_horario"]
        t = lambda dia, hora: time.mktime((2026, 12, dia, hora, 0, 0, 0, 0, -1))
        c, e = self.req("PUT", "/api/horario", {"inicio": 8, "fim": 20, "dias": [0, 1, 2, 3, 4, 5]})
        self.assertEqual((c, e["horario"]), (200, {"inicio": 8, "fim": 20, "dias": [0, 1, 2, 3, 4, 5], "feriados": []}))
        self.assertIsNone(f(t(12, 10)))                      # sábado agora vale
        self.assertIsNone(f(t(14, 19)))                      # segunda, 19h
        self.assertIn("segunda", f(t(13, 10)))               # domingo: próximo dia de envio é segunda
        self.assertEqual(srv.prazo_followup(t(1, 10), t(12, 10))["uteis"], 3)   # sáb 12, seg 14 e ter 15
        for ruim in ({"inicio": 18, "fim": 9, "dias": [0]}, {"inicio": 9, "fim": 18, "dias": []},
                     {"inicio": "x", "fim": 18, "dias": [0]}, {"inicio": 9, "fim": 18, "dias": [7]}):
            self.assertEqual(self.req("PUT", "/api/horario", ruim)[0], 400, ruim)
        self.assertEqual(srv.config["horario"]["fim"], 20)   # o inválido não muda nada
        self.assertEqual(self.req("GET", "/api/status")[1]["versao"], srv.VERSAO)

    def test_feriados(self):
        f = self._orig["fora_horario"]
        t = lambda m, dia, hora: time.mktime((2026, m, dia, hora, 0, 0, 0, 0, -1))
        self.assertEqual(srv.feriado(datetime.date(2026, 12, 25)), "Natal")
        self.assertEqual(srv.feriado(datetime.date(2026, 4, 3)), "Sexta-feira Santa")    # Páscoa: 05/04/2026
        self.assertEqual(srv.feriado(datetime.date(2026, 2, 17)), "Carnaval")
        self.assertEqual(srv.feriado(datetime.date(2026, 6, 4)), "Corpus Christi")
        self.assertIsNone(srv.feriado(datetime.date(2026, 12, 24)))
        msg = f(t(12, 25, 10))                                 # sexta, Natal
        self.assertIn("feriado (Natal)", msg); self.assertIn("segunda", msg)
        # follow-up enviado em 11/12 vence em 25/12: de 21/12 a 25/12 são 4 dias de envio, não 5
        self.assertEqual(srv.prazo_followup(t(12, 11, 10), t(12, 21, 10))["uteis"], 4)
        c, e = self.req("PUT", "/api/horario", {"inicio": 9, "fim": 18, "dias": [0, 1, 2, 3, 4], "feriados": "08/09, 24/12/2026"})
        self.assertEqual((c, e["horario"]["feriados"]), (200, ["09-08", "2026-12-24"]))
        self.assertEqual(srv.feriado(datetime.date(2027, 9, 8)), "Feriado local")
        self.assertIn("feriado", f(t(12, 24, 10)))
        self.assertEqual(self.req("PUT", "/api/horario", {"inicio": 9, "fim": 18, "dias": [0], "feriados": "31/02"})[0], 400)
        self.assertEqual(srv.proximos_feriados(2, t(12, 20, 10)), [{"dia": "2026-12-24", "nome": "Feriado local"},
                                                                    {"dia": "2026-12-25", "nome": "Natal"}])

    def test_envio_direto_pede_confirmacao(self):
        c, r = self.envia("A")
        self.assertEqual((c, r.get("fora_horario")), (409, True)); self.assertEqual(srv.mensagens, {})
        c, _ = self.req("POST", "/api/whatsapp/enviar", {"lead_id": "A", "texto": "Oi", "confirmado": True, "fora_horario_ok": True})
        self.assertEqual(c, 200)
        self.assertEqual(self.req("GET", "/api/envio")[1]["fora_horario"], self.fora)

    def test_rascunho(self):
        r1, _ = srv.criar_rascunho("A", "Oi A")
        c, r = self.req("POST", f"/api/rascunhos/{r1['id']}/enviar", {"confirmado": True})
        self.assertEqual((c, srv.rascunhos[r1["id"]]["estado"]), (409, "pendente"))
        c, _ = self.req("POST", f"/api/rascunhos/{r1['id']}/enviar", {"confirmado": True, "fora_horario_ok": True})
        self.assertEqual(c, 200)
        self.passa_tempo(600)   # intervalo entre envios
        srv.leads["B"]["status"] = "fechado"
        r2, erro = srv.criar_rascunho("B", "Combinado, obrigado!", "resposta")
        self.assertIsNone(erro)
        self.assertEqual(self.req("POST", f"/api/rascunhos/{r2['id']}/enviar", {"confirmado": True})[0], 200)


class Conversa(ServidorHTTP):
    """O agente lê a conversa e prepara uma resposta; o envio continua sendo pela tela Aprovar."""

    def setUp(self):
        super().setUp()
        t = time.time()
        srv.leads["A"].update(status="respondeu", whatsapp="554891112222")   # sem o nono dígito
        jid, alt = "999@lid", "5548991112222@s.whatsapp.net"
        recentes = [rec("L3", False, jid, t - 60, "Quanto fica um site?", alt),
                    rec("L2", True, jid, t - 600, "Segue o portfólio", alt),
                    rec("L1", False, jid, t - 900, "Oi, pode mandar", alt),
                    rec("Z1", False, "888@lid", t - 30, "outra conversa", "5511988887777@s.whatsapp.net")]
        envio = srv.evolution_request
        self.evolution(recentes=recentes)
        falso = srv.evolution_request
        srv.evolution_request = lambda m, p, b=None, timeout=15: envio(m, p, b, timeout) if p.startswith(
            ("/message/sendText", "/instance")) else falso(m, p, b, timeout)

    def test_le_a_conversa_inteira_em_ordem(self):
        c, r = self.req("GET", "/api/leads/A/conversa", navegador=False)
        self.assertEqual(c, 200)
        self.assertEqual([(x["de"], x["texto"]) for x in r["mensagens"]],
                         [("lead", "Oi, pode mandar"), ("voce", "Segue o portfólio"), ("lead", "Quanto fica um site?")])
        self.assertEqual(self.req("GET", "/api/leads/X/conversa", navegador=False)[0], 404)

    def test_rascunho_de_resposta(self):
        srv.leads["B"]["status"] = "descartado"
        _, r = self.req("POST", "/api/rascunhos", {"itens": [
            {"lead_id": "A", "texto": "Fica a partir de R$600. Posso te explicar?", "tipo": "resposta"},
            {"lead_id": "B", "texto": "Oi B", "tipo": "resposta"}]}, navegador=False)
        self.assertEqual([x["tipo"] for x in r["criados"]], ["resposta"])
        self.assertIn("Resposta só para leads", r["erros"][0]["erro"])
        rid = r["criados"][0]["id"]
        self.assertEqual(self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True}, navegador=False)[0], 403)
        c, _ = self.req("POST", f"/api/rascunhos/{rid}/enviar", {"confirmado": True})
        self.assertEqual(c, 200)
        m = next(iter(srv.mensagens.values()))
        self.assertTrue(m["resposta"]); self.assertFalse(m["followup"])
        self.assertEqual(srv.leads["A"]["status"], "respondeu")   # continuar a conversa não muda o funil
        self.assertEqual(srv.leads["A"]["historico"][-1]["txt"], "Resposta enviada pela Evolution API")
        self.assertEqual(self.req("GET", "/api/desempenho")[1]["total"]["enviadas"], 0)   # não é prospecção
        self.assertEqual(self.req("GET", "/api/candidatos?tipo=resposta", navegador=False)[0], 400)
        srv.leads["C"]["status"] = "fechado"   # cliente também recebe resposta
        self.assertEqual(srv.pode_rascunho(srv.leads["C"], "resposta"), None)
        self.assertIn("só para leads em Novo", srv.pode_rascunho(srv.leads["C"], "primeiro"))

    def test_vincular_conversa_sem_numero(self):
        t = time.time()
        srv.leads["B"]["whatsapp"] = "5541999990000"
        sem = [rec("S2", False, "20928097777@lid", t - 100, "Posso pagar dia 30?"), rec("S1", True, "20928097777@lid", t - 200, "Segue o Pix")]
        self.evolution(recentes=sem + [rec("Z1", False, "888@lid", t - 30, "tem telefone", "5511988887777@s.whatsapp.net")])
        self.assertEqual(self.req("GET", "/api/leads/B/conversa", navegador=False)[1]["mensagens"], [])
        _, cs = self.req("GET", "/api/conversas/sem-numero", navegador=False)
        self.assertEqual([(c["jid"], c["n"], c["previa"][-1]["texto"]) for c in cs], [("20928097777@lid", 2, "Posso pagar dia 30?")])
        self.assertEqual(self.req("POST", "/api/leads/B/conversa", {"chat_lid": "x"}, navegador=False)[0], 400)
        c, l = self.req("POST", "/api/leads/B/conversa", {"chat_lid": "20928097777@lid"}, navegador=False)
        self.assertEqual((c, l["chat_lid"]), (200, "20928097777@lid"))
        _, r = self.req("GET", "/api/leads/B/conversa", navegador=False)
        self.assertTrue(r["vinculada"])
        self.assertEqual([x["texto"] for x in r["mensagens"]], ["Segue o Pix", "Posso pagar dia 30?"])
        self.assertEqual(self.req("GET", "/api/conversas/sem-numero", navegador=False)[1], [])   # já vinculada
        self.assertEqual(self.req("POST", "/api/leads/C/conversa", {"chat_lid": "20928097777@lid"}, navegador=False)[0], 409)
        self.req("POST", "/api/leads/B/conversa", {"chat_lid": ""}, navegador=False)
        self.assertNotIn("chat_lid", srv.leads["B"])


class Clientes(ServidorHTTP):
    """Projetos vendidos, parcelas, pagamentos e lembrete (que é só um rascunho)."""

    def test_valores_e_datas(self):
        self.assertEqual([srv._centavos(v) for v in (700, "700,00", "R$ 1.234,56", 12.5, "abc", 0, True)],
                         [70000, 70000, 123456, 1250, None, None, None])
        self.assertEqual(srv.fmt_reais(123456), "R$ 1.234,56")
        self.assertEqual(srv._mais_meses("2026-01-31", 1), "2026-02-28")
        self.assertEqual(srv._mais_meses("2026-11-30", 2), "2027-01-30")
        self.assertEqual(srv._data("30/11/2026", "x"), ("2026-11-30", None))
        self.assertEqual([p["valor"] for p in srv._parcelas(100000, 3, "2026-12-10")], [33333, 33333, 33334])

    def test_projeto_parcelas_e_pagamento(self):
        srv.leads["A"]["status"] = "fechado"
        c, pr = self.req("POST", "/api/leads/A/projetos", {"descricao": "Site", "valor": "700,00", "parcelas": 1,
                                                           "primeiro_vencimento": "2020-11-30", "entregue_em": "23/11/2020"},
                         navegador=False)
        self.assertEqual((c, pr["total"], pr["atrasado"], pr["entregue_em"]), (201, 70000, 70000, "2020-11-23"))
        self.assertEqual(srv.leads["A"]["status"], "fechado")
        _, r = self.req("GET", "/api/resumo", navegador=False)
        self.assertTrue(any("Pagamento atrasado de 1 cliente: Lead A (R$ 700,00)" in x for x in r["afazer"]), r["afazer"])
        self.assertEqual(r["atrasado"], 70000)
        # cliente escolhe parcelar em 3x: só o que está em aberto é dividido
        c, pr = self.req("POST", f"/api/projetos/{pr['id']}/reparcelar", {"parcelas": 3, "primeiro_vencimento": "2099-01-10"},
                         navegador=False)
        self.assertEqual([(p["n"], p["valor"], p["vencimento"]) for p in pr["parcelas"]],
                         [(1, 23333, "2099-01-10"), (2, 23333, "2099-02-10"), (3, 23334, "2099-03-10")])
        self.assertEqual(pr["atrasado"], 0)
        c, pr = self.req("POST", f"/api/projetos/{pr['id']}/parcelas/1/pagar", {"pago_em": "2026-12-08"}, navegador=False)
        self.assertEqual((c, pr["pago"], pr["em_aberto"]), (200, 23333, 46667))
        c, pr = self.req("POST", f"/api/projetos/{pr['id']}/reparcelar", {"parcelas": 1, "primeiro_vencimento": "2099-05-01"},
                         navegador=False)
        self.assertEqual([(p["valor"], bool(p["pago_em"])) for p in pr["parcelas"]], [(23333, True), (46667, False)])
        _, cl = self.req("GET", "/api/clientes", navegador=False)
        self.assertEqual((cl["totais"]["recebido"], cl["totais"]["a_receber"], cl["totais"]["clientes"]), (23333, 46667, 1))
        self.req("POST", f"/api/projetos/{pr['id']}/parcelas/1/desfazer", {}, navegador=False)
        self.assertEqual(self.req("GET", "/api/clientes", navegador=False)[1]["totais"]["recebido"], 0)
        self.assertIn("Projeto: Site, R$ 700,00", " ".join(e["txt"] for e in srv.leads["A"]["historico"]))
        self.assertEqual(self.req("DELETE", f"/api/projetos/{pr['id']}", navegador=False)[0], 200)
        self.assertEqual(self.req("GET", "/api/clientes", navegador=False)[1]["clientes"], [])

    def test_pagamento_parcial(self):
        srv.leads["A"]["status"] = "fechado"
        _, pr = self.req("POST", "/api/leads/A/projetos", {"descricao": "Site", "valor": 700, "parcelas": 1,
                                                           "primeiro_vencimento": "2020-11-30"}, navegador=False)
        url = f"/api/projetos/{pr['id']}/parcelas/1/pagar"
        self.assertEqual(self.req("POST", url, {"valor": "800,00"}, navegador=False)[0], 400)
        c, pr = self.req("POST", url, {"valor": "400,00", "pago_em": "2026-12-08"}, navegador=False)
        self.assertEqual([(p["n"], p["valor"], p["vencimento"], p["pago_em"]) for p in pr["parcelas"]],
                         [(1, 40000, "2020-11-30", "2026-12-08"), (2, 30000, "2020-11-30", None)])
        self.assertEqual((c, pr["pago"], pr["em_aberto"], pr["atrasado"]), (200, 40000, 30000, 30000))
        self.assertEqual(self.req("POST", url, {"valor": 100}, navegador=False)[0], 400)   # parcela 1 já paga
        self.assertIn("falta R$ 300,00", srv.leads["A"]["historico"][-1]["txt"])

    def test_validacoes(self):
        base = {"descricao": "Site", "valor": 700, "parcelas": 1, "primeiro_vencimento": "2099-01-01"}
        for mudanca, erro in (({"valor": "x"}, "Valor"), ({"parcelas": 0}, "Parcelas"), ({"parcelas": 25}, "Parcelas"),
                              ({"primeiro_vencimento": "31/02/2026"}, "Data"), ({"descricao": ""}, "descrição")):
            c, r = self.req("POST", "/api/leads/A/projetos", base | mudanca, navegador=False)
            self.assertEqual(c, 400); self.assertIn(erro, r["erro"])
        self.assertEqual(self.req("POST", "/api/leads/X/projetos", base, navegador=False)[0], 404)
        self.assertEqual(self.req("POST", "/api/projetos/0123456789/parcelas/1/pagar", {}, navegador=False)[0], 404)

    def test_lembrete_e_so_rascunho(self):
        srv.leads["A"]["status"] = "fechado"
        _, pr = self.req("POST", "/api/leads/A/projetos", {"descricao": "Site", "valor": 900, "parcelas": 3,
                                                           "primeiro_vencimento": "2020-01-10"}, navegador=False)
        c, r = self.req("POST", f"/api/projetos/{pr['id']}/lembrete", {}, navegador=False)
        self.assertEqual((c, r["tipo"], r["estado"]), (201, "resposta", "pendente"))
        self.assertIn("parcela 1/3 de R$ 300,00 (Site), que venceu em 10/01", r["texto"])
        self.assertEqual(srv.mensagens, {})   # nada foi enviado
        self.assertEqual(self.req("POST", f"/api/projetos/{pr['id']}/lembrete", {}, navegador=False)[0], 400)   # já há rascunho


class Backup(Base):
    def setUp(self):
        super().setUp()
        self._orig_bk = {n: getattr(srv, n) for n in ("DADOS", "DIR_BACKUP", "backup_erro")}
        srv.DADOS = os.path.join(self.tmp, "dados")
        srv.DIR_BACKUP = os.path.join(self.tmp, "backups")
        os.makedirs(os.path.join(srv.DADOS, "buscas"))
        for nome, obj in (("leads.json", {"L1": {"nome": "X"}}), ("mensagens.json", {}), ("buscas/b1.json", {"id": "b1"})):
            with open(os.path.join(srv.DADOS, nome), "w") as f:
                json.dump(obj, f)
        open(os.path.join(srv.DADOS, "leads.json.tmp"), "w").close()  # gravação pela metade: fica fora
        self.dia = time.mktime((2026, 12, 4, 10, 0, 0, 0, 0, -1))

    def tearDown(self):
        for n, v in self._orig_bk.items():
            setattr(srv, n, v)
        super().tearDown()

    def test_zip_tem_os_dados(self):
        b = srv.fazer_backup(self.dia)
        self.assertEqual(b["arquivo"], "dados-2026-12-04.zip")
        with zipfile.ZipFile(os.path.join(srv.DIR_BACKUP, b["arquivo"])) as z:
            self.assertEqual(sorted(z.namelist()), ["buscas/b1.json", "leads.json", "mensagens.json"])
            self.assertEqual(json.loads(z.read("leads.json")), {"L1": {"nome": "X"}})
        self.assertEqual([n for n in os.listdir(srv.DIR_BACKUP) if n.endswith(".tmp")], [])

    def test_um_por_dia_e_nao_refaz(self):
        self.assertIsNotNone(srv.backup_se_preciso(self.dia))
        self.assertIsNone(srv.backup_se_preciso(self.dia + 3600))      # mesmo dia: não refaz
        self.assertIsNotNone(srv.backup_se_preciso(self.dia + 86400))  # dia seguinte: faz
        self.assertEqual([b["dia"] for b in srv.lista_backups()], ["2026-12-05", "2026-12-04"])

    def test_guarda_so_os_ultimos(self):
        for i in range(srv.BACKUP_MANTER + 3):
            srv.fazer_backup(self.dia + i * 86400)
        bs = srv.lista_backups()
        self.assertEqual(len(bs), srv.BACKUP_MANTER)
        self.assertEqual(bs[-1]["dia"], "2026-12-07")  # os 3 mais antigos saíram

    def test_falha_fica_registrada(self):
        open(srv.DIR_BACKUP, "w").close()  # um arquivo no lugar da pasta: não dá para gravar
        self.assertIsNone(srv.backup_se_preciso(self.dia))
        self.assertTrue(srv.estado_backup()["erro"])


class AvisosDeBackup(unittest.TestCase):
    """Aviso do Início quando o backup geral ou o envio à nuvem falha, ou nem roda."""

    def setUp(self):
        self._orig = {n: getattr(srv, n) for n in ("DIR_BACKUP_GERAL", "_segundos_ligado", "backup_erro")}
        srv.DIR_BACKUP_GERAL, srv.backup_erro = tempfile.mkdtemp(), None
        srv._segundos_ligado = lambda: 1e6
        os.mkdir(os.path.join(srv.DIR_BACKUP_GERAL, "2026-12-22_031500"))
        self.feito = time.mktime(time.strptime("2026-12-22_031500", "%Y-%m-%d_%H%M%S"))

    def tearDown(self):
        for n, v in self._orig.items():
            setattr(srv, n, v)

    def grava(self, nome, **e):
        with open(os.path.join(srv.DIR_BACKUP_GERAL, nome), "w") as f:
            json.dump(e, f)

    def tipos(self, horas):
        return [p["tipo"] for p in srv.problemas_backup(self.feito + horas * 3600)]

    def test_backup_atrasado_ou_com_falha(self):
        self.assertEqual(self.tipos(24), [])
        self.assertEqual(self.tipos(31), ["backup"])
        srv._segundos_ligado = lambda: 60
        self.assertEqual(self.tipos(31), [])                       # acabou de ligar: ainda vai rodar
        self.grava(".estado-backup.json", ok=False, em=self.feito + 60, erro="Parou na cópia.")
        self.assertEqual(self.tipos(1), ["backup"])
        self.assertIn("Parou na cópia.", srv.problemas_backup(self.feito + 3600)[0]["texto"])
        self.grava(".estado-backup.json", ok=False, em=self.feito - 60, erro="x")   # falhou antes, depois deu certo
        self.assertEqual(self.tipos(1), [])
        os.mkdir(os.path.join(srv.DIR_BACKUP_GERAL, "2026-12-23_031500.parcial"))   # incompleto não conta
        srv._segundos_ligado = lambda: 1e6
        self.assertEqual(self.tipos(31), ["backup"])

    def test_envio_a_nuvem(self):
        self.grava(".estado-nuvem.json", ok=True, em=self.feito, ultimo="2026-12-22_031500", erro="")
        self.assertEqual(self.tipos(5), [])
        self.grava(".estado-nuvem.json", ok=True, em=self.feito, ultimo="2026-12-21_031500", erro="")
        self.assertEqual((self.tipos(1), self.tipos(3)), ([], ["nuvem"]))
        self.grava(".estado-nuvem.json", ok=False, em=self.feito, ultimo="", erro="Sem internet.")
        self.assertEqual(self.tipos(1), ["nuvem"])

    def test_sem_backup_geral_nao_avisa(self):
        srv.DIR_BACKUP_GERAL = "/nao/existe"
        self.assertEqual(srv.problemas_backup(), [])
        srv.backup_erro = "22/12 03:00: disco cheio"
        self.assertEqual([p["tipo"] for p in srv.problemas_backup()], ["painel"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
