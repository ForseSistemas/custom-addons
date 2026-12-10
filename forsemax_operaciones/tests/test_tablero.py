# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

MOD = 'forsemax_operaciones.'


@tagged('post_install', '-at_install')
class TestTablero(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hoy = fields.Date.context_today(cls.env['operaciones.novedad'])
        Emp = cls.env['hr.employee']
        cls.ana = Emp.create({'name': 'Tablero Ana', 'identification_id': '0000000101'})
        cls.beto = Emp.create({'name': 'Tablero Beto', 'identification_id': '0000000102'})
        cls.Novedad = cls.env['operaciones.novedad']
        cls.tablero = cls.env.ref(MOD + 'tablero_unico')
        base = 'base.group_user,'
        cls.centralista = new_test_user(
            cls.env, login='tb_centralista', groups=base + MOD + 'group_operaciones_centralista')
        cls.asistente = new_test_user(
            cls.env, login='tb_asistente', groups=base + MOD + 'group_operaciones_asistente')

    def _nov(self, emp, tipo, dias=0, **vals):
        return self.Novedad.create({
            'employee_id': emp.id, 'tipo': tipo, 'turno': 'diurno', 'origen': 'central',
            'fecha': self.hoy + timedelta(days=dias), **vals})

    def test_contadores(self):
        antes = self.tablero.novedades_hoy, self.tablero.faltos_hoy, self.tablero.sin_cobertura
        self._nov(self.ana, 'falto')                 # hoy, sin cobertura
        self._nov(self.beto, 'apoyo', monto=20)      # hoy, pago pendiente
        self._nov(self.beto, 'cambio', dias=-5)      # otro día, sin cobertura
        t = self.tablero
        t.invalidate_recordset()
        self.assertEqual(t.novedades_hoy, antes[0] + 2)
        self.assertEqual(t.faltos_hoy, antes[1] + 1)
        self.assertEqual(t.sin_cobertura, antes[2] + 2)
        self.assertGreaterEqual(t.monto_pendiente, 20)

    def test_acciones_abren_listados_filtrados(self):
        accion = self.tablero.action_ver_faltos_hoy()
        self.assertEqual(accion['res_model'], 'operaciones.novedad')
        self.assertEqual(accion['context'], {'search_default_hoy': 1, 'search_default_faltos': 1})
        self.assertIn('kanban', accion['view_mode'])
        self.assertEqual(self.tablero.action_ver_alertas()['res_model'], 'operaciones.alerta')

    def test_centralista_ve_tablero_pero_no_alertas(self):
        t = self.tablero.with_user(self.centralista)
        # Así lee la pantalla: el contador de alertas está restringido por grupo
        self.assertIn('novedades_hoy', t.read(['novedades_hoy'])[0])
        with self.assertRaises(AccessError):
            t.read(['alertas_activas'])

    def test_asistente_ve_alertas_activas(self):
        for dia in range(3):
            self._nov(self.ana, 'falto', dias=-dia - 10)
        t = self.tablero.with_user(self.asistente)
        self.assertGreaterEqual(t.alertas_activas, 1)

    def test_nadie_modifica_el_tablero(self):
        with self.assertRaises(AccessError):
            self.tablero.with_user(self.asistente).write({'name': 'x'})

    def test_color_por_tipo(self):
        self.assertEqual(self._nov(self.ana, 'falto').color, 1)
        self.assertEqual(self._nov(self.beto, 'descanso_medico').color, 10)
        self.assertEqual(self._nov(self.ana, 'custodia', dias=-3).color, 7)
