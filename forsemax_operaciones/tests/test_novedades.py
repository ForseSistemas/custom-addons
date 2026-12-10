# -*- coding: utf-8 -*-
from datetime import date, timedelta

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

MOD = 'forsemax_operaciones.'


@tagged('post_install', '-at_install')
class TestNovedades(TransactionCase):
    """Reglas de negocio de las novedades de turno y las alertas."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.puesto = cls.env['operaciones.puesto'].create({'name': 'Puesto de prueba'})
        Emp = cls.env['hr.employee']
        # Cédulas ficticias, no corresponden a personas reales.
        cls.ana = Emp.create({
            'name': 'Agente Ana', 'identification_id': '0000000011', 'puesto_id': cls.puesto.id,
        })
        cls.beto = Emp.create({
            'name': 'Agente Beto', 'identification_id': '0000000022', 'puesto_id': cls.puesto.id,
        })
        cls.carla = Emp.create({
            'name': 'Agente Carla', 'identification_id': '0000000033', 'puesto_id': cls.puesto.id,
        })
        cls.Novedad = cls.env['operaciones.novedad']
        cls.Alerta = cls.env['operaciones.alerta']
        cls.hoy = date(2026, 3, 10)

        base = 'base.group_user,'
        cls.centralista = new_test_user(
            cls.env, login='op_centralista', groups=base + MOD + 'group_operaciones_centralista')
        cls.asistente = new_test_user(
            cls.env, login='op_asistente', groups=base + MOD + 'group_operaciones_asistente')
        cls.contabilidad = new_test_user(
            cls.env, login='op_contabilidad', groups=base + MOD + 'group_operaciones_contabilidad')
        cls.th = new_test_user(
            cls.env, login='op_th', groups=base + MOD + 'group_operaciones_talento_humano')
        cls.director = new_test_user(
            cls.env, login='op_director', groups=base + MOD + 'group_operaciones_director')

    def _nov(self, empleado, tipo, fecha=None, turno='diurno', **vals):
        vals.setdefault('origen', 'central')
        return self.Novedad.create({
            'employee_id': empleado.id, 'tipo': tipo,
            'fecha': fecha or self.hoy, 'turno': turno, **vals,
        })

    # ---------- Duplicados y justificaciones ----------

    def test_bloquea_duplicado(self):
        self._nov(self.ana, 'falto')
        with self.assertRaises(ValidationError):
            self._nov(self.ana, 'falto')

    def test_mismo_tipo_en_otro_turno_se_permite(self):
        self._nov(self.ana, 'falto', turno='diurno')
        self.assertTrue(self._nov(self.ana, 'falto', turno='nocturno'))

    def test_justificada_bloquea_falto(self):
        self._nov(self.ana, 'descanso_medico')
        with self.assertRaises(ValidationError):
            self._nov(self.ana, 'falto')

    def test_certificado_absorbe_falto(self):
        falto = self._nov(
            self.ana, 'falto', cubre_id=self.beto.id, monto=15, tipo_pago='guardia_pagada')
        self.assertEqual(falto.estado_pago, 'pendiente')
        for origen in ('central', 'medico_auto'):
            with self.subTest(origen=origen):
                if origen == 'medico_auto':
                    # Reproduce el escenario con un nuevo FALTO
                    falto = self._nov(
                        self.ana, 'falto', fecha=self.hoy + timedelta(days=1),
                        cubre_id=self.beto.id, monto=15, tipo_pago='guardia_pagada')
                    fecha = self.hoy + timedelta(days=1)
                else:
                    fecha = self.hoy
                cert = self._nov(self.ana, 'descanso_medico', fecha=fecha, origen=origen)
                self.assertFalse(falto.exists(), 'El FALTO debe eliminarse')
                self.assertEqual(cert.cubre_id, self.beto)
                self.assertEqual(cert.monto, 15)
                self.assertEqual(cert.estado_pago, 'pendiente')
                self.assertTrue(cert.justificado)

    # ---------- Cobertura ----------

    def test_doble_cobertura_bloqueada(self):
        self._nov(self.ana, 'falto', cubre_id=self.beto.id)
        with self.assertRaises(ValidationError):
            self._nov(self.carla, 'falto', cubre_id=self.beto.id)

    def test_misma_persona_cubre_en_otro_turno(self):
        self._nov(self.ana, 'falto', cubre_id=self.beto.id)
        self.assertTrue(self._nov(self.carla, 'falto', turno='nocturno', cubre_id=self.beto.id))

    def test_no_se_cubre_a_si_mismo(self):
        with self.assertRaises(ValidationError):
            self._nov(self.ana, 'falto', cubre_id=self.ana.id)

    def test_pendiente_cobertura(self):
        falto = self._nov(self.ana, 'falto')
        self.assertTrue(falto.pendiente_cobertura)
        falto.cubre_id = self.beto
        self.assertFalse(falto.pendiente_cobertura)
        self.assertFalse(self._nov(self.carla, 'apoyo').pendiente_cobertura)

    # ---------- Adelanto de guardia ----------

    def _auto(self, empleado):
        return self.Novedad.search([
            ('employee_id', '=', empleado.id), ('origen', '=', 'adelanto_auto')])

    def test_adelanto_diurno_genera_nocturno_mismo_dia(self):
        orig = self._nov(self.ana, 'adelanto_guardia', turno='diurno', cubre_id=self.beto.id)
        auto = self._auto(self.beto)
        self.assertEqual(len(auto), 1)
        self.assertEqual((auto.turno, auto.fecha), ('nocturno', self.hoy))
        self.assertTrue(auto.no_es_falta)
        self.assertEqual(auto.adelanto_origen_id, orig)

    def test_adelanto_nocturno_genera_diurno_dia_siguiente(self):
        self._nov(self.ana, 'adelanto_guardia', turno='nocturno', cubre_id=self.beto.id)
        auto = self._auto(self.beto)
        self.assertEqual(len(auto), 1)
        self.assertEqual((auto.turno, auto.fecha), ('diurno', self.hoy + timedelta(days=1)))

    def test_adelanto_administrativo_no_genera_nada(self):
        self._nov(self.ana, 'adelanto_guardia', turno='administrativo', cubre_id=self.beto.id)
        self.assertFalse(self._auto(self.beto))

    def test_adelanto_sin_cubre_no_genera_nada(self):
        self._nov(self.ana, 'adelanto_guardia')
        self.assertFalse(self.Novedad.search([
            ('origen', '=', 'adelanto_auto'),
            ('employee_id', 'in', (self.ana | self.beto | self.carla).ids),
        ]))

    def test_adelanto_exime_falto(self):
        self._nov(self.ana, 'adelanto_guardia', turno='diurno', cubre_id=self.beto.id)
        with self.assertRaises(ValidationError):
            self._nov(self.beto, 'falto', turno='nocturno')
        # En otro turno el FALTO sí corresponde
        self.assertTrue(self._nov(self.beto, 'falto', turno='diurno'))

    # ---------- Alertas ----------

    def _faltos_seguidos(self, empleado, dias, inicio=None):
        inicio = inicio or self.hoy
        return [self._nov(empleado, 'falto', fecha=inicio + timedelta(days=i)) for i in range(dias)]

    def test_dos_faltos_no_generan_alerta(self):
        self._faltos_seguidos(self.ana, 2)
        self.assertFalse(self.Alerta.search([('employee_id', '=', self.ana.id)]))

    def test_tres_faltos_consecutivos_generan_una_alerta(self):
        self._faltos_seguidos(self.ana, 3)
        alerta = self.Alerta.search([('employee_id', '=', self.ana.id)])
        self.assertEqual(len(alerta), 1)
        self.assertEqual(alerta.tipo, 'consecutivas')
        self.assertEqual(alerta.dias_consecutivos, 3)
        self.assertEqual(alerta.fecha_inicio, self.hoy)
        self.assertEqual(alerta.fecha_fin, self.hoy + timedelta(days=2))

    def test_cuarto_falto_actualiza_la_alerta(self):
        self._faltos_seguidos(self.ana, 4)
        alerta = self.Alerta.search([('employee_id', '=', self.ana.id)])
        self.assertEqual(len(alerta), 1)
        self.assertEqual(alerta.dias_consecutivos, 4)
        self.assertEqual(alerta.fecha_fin, self.hoy + timedelta(days=3))

    def test_falto_registrado_tarde_completa_la_racha(self):
        """Se registran los días 0, 2 y 3 y al final el día 1: debe saltar la alerta."""
        for dia in (0, 2, 3):
            self._nov(self.ana, 'falto', fecha=self.hoy + timedelta(days=dia))
        self.assertFalse(self.Alerta.search([('employee_id', '=', self.ana.id)]))
        self._nov(self.ana, 'falto', fecha=self.hoy + timedelta(days=1))
        alerta = self.Alerta.search([('employee_id', '=', self.ana.id)])
        self.assertEqual(len(alerta), 1)
        self.assertEqual(alerta.dias_consecutivos, 4)
        self.assertEqual(alerta.fecha_inicio, self.hoy)

    def test_falto_atrasado_no_duplica_la_alerta(self):
        self._faltos_seguidos(self.ana, 3, inicio=self.hoy + timedelta(days=1))
        self._nov(self.ana, 'falto', fecha=self.hoy)   # extiende la racha hacia atrás
        alertas = self.Alerta.search([('employee_id', '=', self.ana.id)])
        self.assertEqual(len(alertas), 1)
        self.assertEqual(alertas.dias_consecutivos, 4)
        self.assertEqual(alertas.fecha_inicio, self.hoy)

    def test_faltos_no_consecutivos_no_alertan(self):
        for dia in (0, 1, 3):
            self._nov(self.ana, 'falto', fecha=self.hoy + timedelta(days=dia))
        self.assertFalse(self.Alerta.search([('employee_id', '=', self.ana.id)]))

    def test_alerta_notifica_a_los_grupos(self):
        self._faltos_seguidos(self.ana, 3)
        alerta = self.Alerta.search([('employee_id', '=', self.ana.id)])
        destinatarios = alerta.activity_ids.user_id
        self.assertIn(self.director, destinatarios)
        self.assertIn(self.asistente, destinatarios)
        self.assertNotIn(self.centralista, destinatarios)

    def test_atender_alerta_cierra_actividades(self):
        self._faltos_seguidos(self.ana, 3)
        alerta = self.Alerta.search([('employee_id', '=', self.ana.id)])
        alerta.with_user(self.asistente).action_atender()
        self.assertEqual(alerta.state, 'atendida')
        self.assertEqual(alerta.atendido_por_id, self.asistente)
        self.assertFalse(alerta.activity_ids)

    def test_renuncia_genera_una_sola_alerta_activa(self):
        self._nov(self.ana, 'renuncia', origen='talento_humano')
        self._nov(self.ana, 'renuncia', fecha=self.hoy + timedelta(days=1), origen='talento_humano')
        alertas = self.Alerta.search([('employee_id', '=', self.ana.id), ('tipo', '=', 'renuncia')])
        self.assertEqual(len(alertas), 1)

    # ---------- Permisos ----------

    def _vals(self, empleado, tipo='falto', **extra):
        return {'employee_id': empleado.id, 'tipo': tipo, 'fecha': self.hoy,
                'turno': 'diurno', **extra}

    def test_centralista_registra_pero_no_lee_alertas(self):
        Novedad = self.Novedad.with_user(self.centralista)
        for dia in range(3):
            vals = self._vals(self.ana)
            vals['fecha'] = self.hoy + timedelta(days=dia)
            Novedad.create(vals)
        # La alerta se creó aunque el centralista no tiene acceso al modelo
        self.assertEqual(self.Alerta.search_count([('employee_id', '=', self.ana.id)]), 1)
        with self.assertRaises(AccessError):
            self.Alerta.with_user(self.centralista).search([])

    def test_centralista_no_elimina(self):
        falto = self._nov(self.ana, 'falto')
        with self.assertRaises(AccessError):
            falto.with_user(self.centralista).unlink()

    def test_asistente_elimina_solo_faltos(self):
        falto = self._nov(self.ana, 'falto')
        cambio = self._nov(self.beto, 'cambio')
        falto.with_user(self.asistente).unlink()
        self.assertFalse(falto.exists())
        with self.assertRaises(AccessError):
            cambio.with_user(self.asistente).unlink()
        self.assertTrue(cambio.exists())

    def test_director_elimina_cualquier_novedad(self):
        cambio = self._nov(self.beto, 'cambio')
        cambio.with_user(self.director).unlink()
        self.assertFalse(cambio.exists())

    def test_contabilidad_solo_lectura(self):
        falto = self._nov(self.ana, 'falto')
        self.assertTrue(falto.with_user(self.contabilidad).read(['tipo']))
        with self.assertRaises(AccessError):
            self.Novedad.with_user(self.contabilidad).create(self._vals(self.beto))
        with self.assertRaises(AccessError):
            falto.with_user(self.contabilidad).write({'motivo': 'x'})

    def test_talento_humano_registra_renuncia(self):
        nov = self.Novedad.with_user(self.th).create(
            self._vals(self.ana, 'renuncia', origen='talento_humano'))
        self.assertEqual(nov.tipo, 'renuncia')
        self.assertEqual(self.Alerta.search_count([('employee_id', '=', self.ana.id)]), 1)

    # ---------- Varios ----------

    def test_onchange_cedula(self):
        rec = self.Novedad.new({'cedula_buscar': '0000000022'})
        self.assertFalse(rec._onchange_cedula_buscar())
        self.assertEqual(rec.employee_id, self.beto)

    def test_onchange_cedula_inexistente_avisa(self):
        rec = self.Novedad.new({'cedula_buscar': '9999999999'})
        aviso = rec._onchange_cedula_buscar()
        self.assertIn('warning', aviso)
        self.assertFalse(rec.employee_id)

    def test_onchange_cedula_corta_se_ignora(self):
        rec = self.Novedad.new({'cedula_buscar': '12345'})
        self.assertIsNone(rec._onchange_cedula_buscar())

    def test_onchange_cedula_de_quien_cubre(self):
        rec = self.Novedad.new({'cubre_cedula_buscar': '0000000033'})
        rec._onchange_cubre_cedula_buscar()
        self.assertEqual(rec.cubre_id, self.carla)

    def test_pago_pendiente_si_hay_monto(self):
        con = self._nov(self.ana, 'falto', monto=10)
        sin = self._nov(self.beto, 'falto')
        sin_pago = self._nov(self.carla, 'renuncia', origen='talento_humano')
        self.assertEqual(con.estado_pago, 'pendiente')
        self.assertEqual(sin.estado_pago, 'no_aplica')
        self.assertEqual(sin_pago.estado_pago, 'no_aplica')

    def test_puesto_hereda_del_agente(self):
        nov = self._nov(self.ana, 'falto')
        self.assertEqual(nov.puesto_id, self.puesto)
        self.assertEqual(self.puesto.employee_count, 3)
