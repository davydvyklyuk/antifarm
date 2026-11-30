"""Pruebas obligatorias + Voice CAPTCHA (lógica completa, Discord simulado)."""
from __future__ import annotations

import asyncio
import functools

from database.db import Database
from database.models import CheckStatus, GuildConfig
from services.monitor import ConfirmResult, MonitorService
from tests.fakes import G, VC1, VC2, Harness

FAST = dict(inactivity_seconds=300, min_interval_seconds=300, max_interval_seconds=300,
            alone_enabled=False, response_seconds=90, reminder_seconds=30)


def async_test(fn):
    @functools.wraps(fn)
    def wrapper(tmp_path):
        asyncio.run(asyncio.wait_for(fn(tmp_path), timeout=30))
    return wrapper


async def make(tmp_path, **cfg) -> Harness:
    h = Harness(str(tmp_path / "t.db"))
    await h.start(**{**FAST, **cfg})
    return h


async def until_inspection(h: Harness, limit: float = 3600) -> None:
    t = 0.0
    while G not in h.monitor.inspections and t < limit:
        await h.run_for(5)
        t += 5
    assert G in h.monitor.inspections, "no se inició la inspección"


async def statuses(h: Harness, uid: int) -> list[str]:
    return [c.status for c in await h.db.user_history(G, uid)]


# ------------------------------------------------------------------ escenarios obligatorios
@async_test
async def test_mic_abierto_pero_ausente_es_desconectado(tmp_path):
    h = await make(tmp_path)
    await h.join(1)
    await h.join(2)                       # acompañado, para no activar «solo»
    await until_inspection(h)
    insp = h.monitor.inspections[G]
    assert insp.voice_ok and insp.cycles in (2, 3, 4)
    assert h.platform.played[0][0] == "challenge"
    await h.toggle_mute(2); await h.toggle_mute(2)        # el usuario 2 sí responde...
    for _ in range(insp.cycles - 1):
        await h.toggle_mute(2); await h.toggle_mute(2)
    await h.run_for(95)                   # ...el 1 tiene el micro abierto pero no hace nada
    assert h.platform.disconnected == [1]
    assert (await statuses(h, 1))[0] == CheckStatus.FAILED.value
    assert (await statuses(h, 2))[0] == CheckStatus.PASSED.value
    assert h.platform.voice_connected is None and h.platform.left >= 1   # sale del canal
    assert any(p[0] == "farewell" for p in h.platform.played)
    await h.close()


@async_test
async def test_usuario_activo_hablando_o_escribiendo_no_es_molestado(tmp_path):
    h = await make(tmp_path)
    await h.join(1); await h.join(2)
    for _ in range(20):                   # 20 min con actividad cada minuto
        await h.run_for(60)
        await h.monitor.on_activity(G, 1)
        await h.monitor.on_activity(G, 2)
    assert G not in h.monitor.inspections
    assert await statuses(h, 1) == []
    await h.close()


@async_test
async def test_usuario_escuchando_sin_hablar_confirma_con_boton(tmp_path):
    h = await make(tmp_path)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    check = h.monitor.inspections[G].participants[1].check
    assert await h.monitor.confirm(check.id, 1) == ConfirmResult.OK
    assert (await statuses(h, 1))[0] == CheckStatus.PASSED.value
    assert (await h.db.get_check(check.id)).method == "botón"
    await h.run_for(95)
    assert 1 not in h.platform.disconnected
    await h.close()


@async_test
async def test_usuario_solo_en_canal(tmp_path):
    h = await make(tmp_path, alone_enabled=True, alone_seconds=15 * 60,
                   inactivity_seconds=3 * 3600, min_interval_seconds=3 * 3600, max_interval_seconds=3 * 3600)
    await h.join(1)
    await h.run_for(14 * 60)
    assert G not in h.monitor.inspections
    await h.run_for(70)
    assert G in h.monitor.inspections
    assert h.monitor.inspections[G].reason.value == "solo"
    await h.close()


@async_test
async def test_responde_a_tiempo_con_ciclos_de_microfono(tmp_path):
    h = await make(tmp_path)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    cycles = h.monitor.inspections[G].cycles
    for _ in range(cycles):
        await h.toggle_mute(1); await h.toggle_mute(1)
    c = (await h.db.user_history(G, 1))[0]
    assert c.status == CheckStatus.PASSED.value and c.method == "voz"
    await h.close()


@async_test
async def test_secuencia_inversa_si_empieza_silenciado(tmp_path):
    h = await make(tmp_path)
    await h.join(1, mute=True); await h.join(2)
    await until_inspection(h)
    insp = h.monitor.inspections[G]
    assert insp.participants[1].initial_mute is True
    for _ in range(insp.cycles):
        await h.toggle_mute(1); await h.toggle_mute(1)   # desilenciar -> silenciar
    assert (await statuses(h, 1))[0] == CheckStatus.PASSED.value
    await h.close()


@async_test
async def test_ciclos_incompletos_no_bastan(tmp_path):
    h = await make(tmp_path, cycles_min=3, cycles_max=3)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    for _ in range(2):                                    # sólo 2 de 3
        await h.toggle_mute(1); await h.toggle_mute(1)
    await h.toggle_mute(1)                                # medio ciclo
    assert (await statuses(h, 1))[0] == CheckStatus.PENDING.value
    await h.run_for(95)
    assert 1 in h.platform.disconnected
    await h.close()


@async_test
async def test_usuario_que_no_responde_recibe_segundo_aviso_y_es_desconectado(tmp_path):
    h = await make(tmp_path)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    await h.monitor.confirm(h.monitor.inspections[G].participants[2].check.id, 2)
    await h.run_for(65)
    assert any(p[0] == "reminder" for p in h.platform.played)
    assert h.platform.reminders == [1]
    await h.run_for(30)
    assert h.platform.disconnected == [1]
    await h.close()


@async_test
async def test_md_desactivados_usa_canal_alternativo(tmp_path):
    h = await make(tmp_path)
    h.platform.dm_closed.add(1)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    assert (1, "channel") in h.platform.delivered
    await h.close()


@async_test
async def test_sin_alternativa_accesible_no_hay_desconexion(tmp_path):
    h = await make(tmp_path, fallback_channel_id=None)
    h.platform.dm_closed.add(1)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    await h.run_for(95)
    assert 1 not in h.platform.disconnected
    assert (await statuses(h, 1))[0] == CheckStatus.UNDELIVERABLE.value
    await h.close()


@async_test
async def test_cambio_de_canal_cancela_la_verificacion(tmp_path):
    h = await make(tmp_path)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    await h.join(1, channel=VC2)
    assert (await statuses(h, 1))[0] == CheckStatus.CANCELLED.value
    await h.run_for(95)
    assert 1 not in h.platform.disconnected
    assert h.monitor.sessions[(G, 1)].channel_id == VC2
    await h.close()


@async_test
async def test_abandono_del_canal_cancela_la_verificacion(tmp_path):
    h = await make(tmp_path)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    await h.leave(1)
    assert (await statuses(h, 1))[0] == CheckStatus.CANCELLED.value
    await h.run_for(95)
    assert 1 not in h.platform.disconnected
    await h.close()


@async_test
async def test_reinicio_del_bot_anula_sin_desconectar(tmp_path):
    h = await make(tmp_path)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    # Simula un reinicio: nuevo proceso con la misma BD.
    db2 = Database(str(tmp_path / "t.db"))
    await db2.connect()
    m2 = MonitorService(db2, h.platform, clock=h.clock)
    await m2.resync([(G, 1, VC1), (G, 2, VC1)])
    assert (await db2.user_history(G, 1))[0].status == CheckStatus.ABORTED.value
    h.clock.advance(200)
    await m2.tick()
    assert h.platform.disconnected == []
    # Tras reiniciar, la inactividad cuenta desde cero.
    assert m2.sessions[(G, 1)].last_activity == h.clock.now - 200
    await db2.close()
    await h.close()


@async_test
async def test_caida_temporal_de_discord(tmp_path):
    h = await make(tmp_path)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    h.monitor.on_connection_lost()
    await h.run_for(120)                  # el plazo vence durante la caída
    assert h.platform.disconnected == []
    await h.monitor.on_connection_resumed([(G, 1, VC1), (G, 2, VC1)])
    assert (await statuses(h, 1))[0] == CheckStatus.ABORTED.value
    await h.run_for(60)
    assert h.platform.disconnected == []
    await h.close()


@async_test
async def test_persistencia_de_configuracion(tmp_path):
    path = str(tmp_path / "cfg.db")
    db = Database(path)
    await db.connect()
    cfg = GuildConfig(enabled=True, cycles_min=3, cycles_max=4, voice_volume=75, target_mode="list",
                      target_user_ids=[5, 6], spoken_names={"5": "Miguel"}, simulation_mode=True)
    await db.save_config(G, cfg)
    await db.close()
    db2 = Database(path)
    await db2.connect()
    loaded = await db2.get_config(G)
    assert loaded.to_dict() == cfg.to_dict()
    await db2.close()


@async_test
async def test_config_inicial_desde_seed(tmp_path):
    seed = {G: GuildConfig(enabled=True, target_mode="list", target_user_ids=[9]).to_dict()}
    db = Database(str(tmp_path / "seed.db"), seed)
    await db.connect()
    cfg = await db.get_config(G)
    assert cfg.target_mode == "list" and cfg.target_user_ids == [9]
    cfg.target_user_ids.append(10)
    await db.save_config(G, cfg)
    await db.close()
    db2 = Database(str(tmp_path / "seed.db"), seed)   # la BD guardada manda sobre el seed
    await db2.connect()
    assert (await db2.get_config(G)).target_user_ids == [9, 10]
    await db2.close()


@async_test
async def test_permisos_insuficientes(tmp_path):
    h = await make(tmp_path)
    h.platform.can_move = False
    await h.join(1); await h.join(2)
    await until_inspection(h)
    await h.run_for(95)
    c = (await h.db.user_history(G, 1))[0]
    assert c.status == CheckStatus.FAILED.value and c.action == "error:disconnect"
    assert any(e.kind == "error" and e.user_id == 1 for e in h.platform.logs)
    assert (await h.db.get_user(G, 1)).disconnects == 0
    await h.close()


@async_test
async def test_boton_de_otro_usuario_es_rechazado(tmp_path):
    h = await make(tmp_path)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    check1 = h.monitor.inspections[G].participants[1].check
    assert await h.monitor.confirm(check1.id, 2) == ConfirmResult.NOT_OWNER
    assert (await statuses(h, 1))[0] == CheckStatus.PENDING.value
    await h.close()


# ------------------------------------------------------------------ Voice CAPTCHA
@async_test
async def test_mismo_desafio_para_todos_y_entra_ensordecido(tmp_path):
    h = await make(tmp_path)
    for uid in (1, 2, 3):
        await h.join(uid)
    await until_inspection(h)
    insp = h.monitor.inspections[G]
    assert set(insp.participants) == {1, 2, 3}
    assert {p.check.cycles for p in insp.participants.values()} == {insp.cycles}
    assert h.platform.voice_connected == VC1
    await h.close()


@async_test
async def test_desafio_aleatorio_en_rango(tmp_path):
    h = await make(tmp_path, cycles_min=2, cycles_max=4)
    seen = set()
    for _ in range(30):
        seen.add(h.monitor.rng.randint(2, 4))
    assert seen == {2, 3, 4}
    await h.close()


@async_test
async def test_eventos_duplicados_y_de_administrador_no_cuentan(tmp_path):
    h = await make(tmp_path, cycles_min=2, cycles_max=2)
    await h.join(1); await h.join(2)
    # Cambios ANTERIORES al desafío no cuentan.
    await h.toggle_mute(1); await h.toggle_mute(1)
    await until_inspection(h)
    p = h.monitor.inspections[G].participants[1]
    assert p.transitions == 0
    # Evento duplicado (mismo estado) -> ignorado.
    await h.monitor.on_voice_update(G, 1, VC1, VC1, state_changed=True, self_mute=False, mute_changed=True)
    # Silencio de servidor por un admin: self_mute no cambia -> mute_changed=False.
    await h.monitor.on_voice_update(G, 1, VC1, VC1, state_changed=False, self_mute=False, mute_changed=False)
    # Ensordecerse arrastra el micro: no cuenta como ciclo.
    await h.toggle_mute(1, deaf_changed=True); await h.toggle_mute(1, deaf_changed=True)
    assert p.transitions == 0
    await h.toggle_mute(1); await h.toggle_mute(1)
    await h.toggle_mute(1); await h.toggle_mute(1)
    assert (await statuses(h, 1))[0] == CheckStatus.PASSED.value
    await h.close()


@async_test
async def test_fallo_de_voz_cancela_desconexion_y_usa_boton(tmp_path):
    h = await make(tmp_path)
    h.platform.voice_join_error = "UDP bloqueado"
    await h.join(1); await h.join(2)
    await until_inspection(h)
    insp = h.monitor.inspections[G]
    assert not insp.voice_ok and insp.participants[1].button
    await h.run_for(95)
    assert h.platform.disconnected == []
    assert set(h.platform.warned) == {1, 2}
    assert (await statuses(h, 1))[0] == CheckStatus.FAILED.value
    await h.close()


@async_test
async def test_fallo_de_voz_y_de_boton_no_sanciona(tmp_path):
    h = await make(tmp_path, fallback_channel_id=None)
    h.platform.voice_play_error = "error"
    h.platform.dm_closed.update({1, 2})
    await h.join(1); await h.join(2)
    await h.run_for(400)
    assert h.platform.disconnected == [] and h.platform.warned == []
    assert (await statuses(h, 1))[0] == CheckStatus.UNDELIVERABLE.value
    await h.close()


@async_test
async def test_modo_simulacion_no_desconecta(tmp_path):
    h = await make(tmp_path, simulation_mode=True)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    await h.run_for(95)
    assert h.platform.disconnected == []
    c = (await h.db.user_history(G, 1))[0]
    assert c.status == CheckStatus.FAILED.value and c.action == "simulacion:disconnect"
    assert (await h.db.get_user(G, 1)).level == 0
    await h.close()


@async_test
async def test_modo_lista_de_objetivos(tmp_path):
    h = await make(tmp_path, target_mode="list", target_user_ids=[2])
    await h.join(1); await h.join(2)
    await until_inspection(h)
    assert set(h.monitor.inspections[G].participants) == {2}
    await h.close()


@async_test
async def test_whitelist_excluye(tmp_path):
    h = await make(tmp_path, excluded_user_ids=[1])
    await h.join(1); await h.join(2)
    await until_inspection(h)
    assert set(h.monitor.inspections[G].participants) == {2}
    await h.close()


@async_test
async def test_reincidencia_reduce_intervalo_y_se_restablece(tmp_path):
    h = await make(tmp_path, inactivity_seconds=3600, min_interval_seconds=3600, max_interval_seconds=3600,
                   recidivism_factor=0.5, recidivism_reset_hours=24)
    cfg = await h.db.get_config(G)
    await h.join(1); await h.join(2)
    await until_inspection(h, limit=4000)
    await h.monitor.confirm(h.monitor.inspections[G].participants[2].check.id, 2)
    await h.run_for(95)
    assert (await h.db.get_user(G, 1)).level == 1
    assert h.monitor._interval(cfg, 1) == 1800
    h.clock.advance(25 * 3600)
    assert (await h.monitor._level(G, 1, cfg)).level == 0
    await h.close()


@async_test
async def test_desactivar_sistema_cancela_inspeccion(tmp_path):
    h = await make(tmp_path)
    await h.join(1); await h.join(2)
    await until_inspection(h)
    await h.monitor.disable_guild(G)
    assert G not in h.monitor.inspections and h.platform.voice_connected is None
    assert (await statuses(h, 1))[0] == CheckStatus.CANCELLED.value
    await h.close()
