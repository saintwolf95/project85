"""Regresiones para los perfiles permitidos del AI Copilot."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from app.copilot_models import create_copilot_completion, get_copilot_model_profile
from app.copilot_prompt import VERSION_DICCIONARIO, mensajes_estables
from app.copilot_telemetria import MedicionTurno, medicion
from app.llm_gateway import create_text_response


class CopilotModelProfilesTests(TestCase):
    def test_profiles_exponen_la_jerarquia_luna_terra_sol(self):
        self.assertEqual(get_copilot_model_profile("luna"), {
            "model": "gpt-5.6-luna", "reasoning_effort": "none", "advanced": False,
        })
        self.assertEqual(get_copilot_model_profile("terra"), {
            "model": "gpt-5.6-terra", "reasoning_effort": "medium", "advanced": True,
        })
        self.assertEqual(get_copilot_model_profile("sol"), {
            "model": "gpt-5.6-sol", "reasoning_effort": "high", "advanced": True,
        })

    def test_valores_heredados_y_desconocidos_tienen_un_destino_seguro(self):
        self.assertEqual(get_copilot_model_profile("fast")["model"], "gpt-5.6-luna")
        self.assertEqual(get_copilot_model_profile("thinking")["model"], "gpt-5.6-terra")
        self.assertEqual(get_copilot_model_profile("ultra_thinking")["model"], "gpt-5.6-sol")
        self.assertEqual(get_copilot_model_profile("no-permitido")["model"], "gpt-5.6-terra")

    def test_completacion_solo_usa_el_modelo_y_esfuerzo_del_perfil(self):
        completion = Mock(return_value=SimpleNamespace(choices=[]))
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=completion)))

        response, model_name = create_copilot_completion(
            client,
            [{"role": "developer", "content": "instrucción"}],
            "sol",
        )

        self.assertEqual(response.choices, [])
        self.assertEqual(model_name, "gpt-5.6-sol")
        completion.assert_called_once_with(
            model="gpt-5.6-sol",
            messages=[{"role": "developer", "content": "instrucción"}],
            reasoning_effort="high",
        )

    def test_fallback_solo_cubre_falta_de_acceso_al_modelo(self):
        class ModelAccessError(Exception):
            status_code = 403

        completion = Mock(side_effect=[
            ModelAccessError("model not available for this account"),
            SimpleNamespace(choices=[]),
        ])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=completion)))

        with patch.dict("os.environ", {"COPILOT_MODEL_FALLBACK": ""}):
            _, model_name = create_copilot_completion(client, [{"role": "user", "content": "hola"}], "terra")

        self.assertEqual(model_name, "gpt-6-luna")
        self.assertEqual(completion.call_args_list[0].kwargs["model"], "gpt-5.6-terra")
        self.assertEqual(completion.call_args_list[1].kwargs["model"], "gpt-6-luna")
        self.assertEqual(completion.call_args_list[1].kwargs["reasoning_effort"], "none")

    def test_no_reintenta_parametros_invalidos_ni_cuota(self):
        for codigo, mensaje in ((400, "Invalid reasoning effort for this model"), (429, "model rate limit")):
            error = RuntimeError(mensaje)
            error.status_code = codigo
            completion = Mock(side_effect=error)
            client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=completion)))
            with self.assertRaises(RuntimeError):
                create_copilot_completion(client, [{"role": "user", "content": "hola"}], "terra")
            completion.assert_called_once()


class CopilotGenSeisTests(TestCase):
    def setUp(self):
        variables = patch.dict("os.environ", {"COPILOT_MODEL_GEN": "6", "COPILOT_PERSIST_REASONING": "false"})
        variables.start()
        self.addCleanup(variables.stop)
        self.resultado = SimpleNamespace(
            id="resp_ejemplo", status="completed", model="gpt-6.2-sol", output_text="Narración ficticia",
            usage=SimpleNamespace(input_tokens=1300, output_tokens=20, total_tokens=1320,
                                  input_tokens_details=SimpleNamespace(cached_tokens=1024, cache_write_tokens=0)),
        )
        self.responses = Mock(return_value=self.resultado)
        self.chat = Mock()
        self.client = SimpleNamespace(responses=SimpleNamespace(create=self.responses),
                                      chat=SimpleNamespace(completions=SimpleNamespace(create=self.chat)))
        self.turno = MedicionTurno(0, empresa_id=7, puede_encadenar=True, alcance_remoto="alcance")
        token = medicion.set(self.turno)
        self.addCleanup(medicion.reset, token)

    def enviar(self, evidencia="resultado 123", historia=None):
        mensajes = mensajes_estables("Instrucciones", evidencia, historia or [{"role": "user", "content": "Ventas"}])
        return create_copilot_completion(self.client, mensajes, "terra",
                                         version_diccionario=VERSION_DICCIONARIO, permite_continuar=True)

    def test_prefijo_estable_cache_por_empresa_y_uso_normalizado(self):
        a, nombre = self.enviar("resultado anterior")
        self.enviar("resultado distinto")
        primero, segundo = [c.kwargs for c in self.responses.call_args_list]
        self.assertEqual(nombre, "gpt-6.2-sol")
        self.assertEqual(a.choices[0].message.content, "Narración ficticia")
        self.assertEqual(primero["reasoning"], {"effort": "medium"})
        self.assertEqual(primero["input"][0], segundo["input"][0])
        self.assertNotEqual(primero["input"][1], segundo["input"][1])
        self.assertTrue(primero["prompt_cache_key"].startswith("fivemin:copilot:7:"))
        self.assertFalse(primero["store"])
        self.turno.empresa_id = 8
        self.enviar()
        self.assertNotEqual(primero["prompt_cache_key"], self.responses.call_args.kwargs["prompt_cache_key"])
        self.assertEqual(self.turno.cacheados, 3072)
        self.chat.assert_not_called()

    def test_astra_no_envia_none_ni_parametros_de_muestreo(self):
        with patch.dict("os.environ", {"COPILOT_SOL_EFFORT": "none"}):
            perfil = get_copilot_model_profile("sol")
            self.assertEqual(perfil["reasoning_effort"], "medium")
        create_text_response(self.client, model="gpt-6.2-astra", effort="high", messages=[
            {"role": "user", "content": "Hola"}], temperature=.2, top_p=.9, logprobs=True, top_logprobs=3,
            include=["message.output_text.logprobs"], store=False)
        kwargs = self.responses.call_args.kwargs
        self.assertTrue({"temperature", "top_p", "logprobs", "top_logprobs"}.isdisjoint(kwargs))
        self.assertEqual(kwargs["include"], [])

    def test_continuidad_con_datos_nuevos_y_recuperacion_si_caduca(self):
        with patch.dict("os.environ", {"COPILOT_PERSIST_REASONING": "true"}):
            self.enviar("evidencia antigua")
            self.turno.anterior_remoto, self.turno.remoto = self.turno.remoto, None
            historia = [{"role": "user", "content": "anterior"}, {"role": "assistant", "content": "resultado anterior"},
                        {"role": "user", "content": "lo mismo"}]
            error = RuntimeError("previous response not found")
            error.status_code = 404
            self.responses.side_effect = [error, self.resultado]
            self.enviar("evidencia nueva", historia)
            encadenada, completa = [c.kwargs for c in self.responses.call_args_list[-2:]]
            self.assertEqual(encadenada["previous_response_id"], "resp_ejemplo")
            self.assertTrue(encadenada["store"])
            self.assertEqual(encadenada["reasoning"]["context"], "all_turns")
            self.assertEqual(len(encadenada["input"]), 2)
            self.assertIn("evidencia nueva", encadenada["input"][0]["content"])
            self.assertNotIn("previous_response_id", completa)
            self.assertEqual(len(completa["input"]), 5)
            self.assertEqual(self.turno.remoto["profundidad"], 1)

    def test_continuidad_ignora_cambios_de_alcance(self):
        with patch.dict("os.environ", {"COPILOT_PERSIST_REASONING": "true"}):
            self.enviar()
            self.turno.anterior_remoto = self.turno.remoto
            self.turno.alcance_remoto = "nuevo alcance"
            self.enviar()
            self.assertNotIn("previous_response_id", self.responses.call_args.kwargs)
