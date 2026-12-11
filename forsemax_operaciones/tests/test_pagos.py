# -*- coding: utf-8 -*-
from datetime import date

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.forsemax_operaciones.models.operaciones_pago import periodo_nomina

MOD = 'forsemax_operaciones.'


@tagged('post_install', '-at_install')
class TestPagos(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        puesto = cls.env['operaciones.puesto'].create({'name': 'Puesto pagos'})
        Emp = cls.env['hr.employee']
        cls.ana = Emp.create({'name': 'Ana Falta', 'identification_id': '0000000011',
                              'puesto_id': puesto.id})
        cls.carla = Emp.create({'name': 'Carla Cubre', 'identification_id': '0000000033',
                                'puesto_id': puesto.id})
        base = 'base.group_user,'
        cls.conta = new_test_user(cls.env, login='pg_conta',
                                  groups=base + MOD + 'group_operaciones_contabilidad')
        cls.asistente = new_test_user(cls.env, login='pg_asis',
                                      groups=base + MOD + 'group_operaciones_asistente')
        cls.director = new_test_user(cls.env, login='pg_dir',
                                     groups=base + MOD + 'group_operaciones_director')

    def _nov(self, fecha=date(2026, 3, 10), monto=15.0, empleado=None, **kw):
        return self.env['operaciones.novedad'].create({
            'employee_id': (empleado or self.ana).id, 'tipo': 'falto', 'fecha': fecha,
            'origen': 'central', 'cubre_id': self.carla.id, 'monto': monto,
            'tipo_pago': 'guardia_pagada', **kw,
        })

    def _pago(self, nov, user=None, **kw):
        vals = {'novedad_id': nov.id, 'metodo': 'transferencia', 'banco': 'pichincha',
                'tipo_cuenta': 'ahorros', 'nro_cuenta': '123456', 'beneficiario': 'Carla',
                'comprobante': 'CMP-1', **kw}
        return self.env['operaciones.pago'].with_user(user or self.conta).create(vals)

    def test_periodo_21_a_20(self):
        self.assertEqual(periodo_nomina(date(2026, 3, 10)), (date(2026, 2, 21), date(2026, 3, 20)))
        self.assertEqual(periodo_nomina(date(2026, 3, 21)), (date(2026, 3, 21), date(2026, 4, 20)))
        self.assertEqual(periodo_nomina(date(2026, 12, 25)), (date(2026, 12, 21), date(2027, 1, 20)))
        self.assertEqual(periodo_nomina(date(2026, 1, 5)), (date(2025, 12, 21), date(2026, 1, 20)))

    def test_pago_marca_novedad_pagada_y_calcula_total(self):
        nov = self._nov()
        self.assertEqual(nov.estado_pago, 'pendiente')
        pago = self._pago(nov, metodo='cajero')
        self.assertEqual(pago.recargo, 0.45)
        self.assertAlmostEqual(pago.total, 15.45)
        self.assertEqual(nov.estado_pago, 'pagado')
        self.assertEqual(pago.periodo, '2026-03')

    def test_recargo_por_metodo(self):
        n1, n2 = self._nov(), self._nov(fecha=date(2026, 3, 11))
        self.assertEqual(self._pago(n1, metodo='transferencia').recargo, 0.0)
        p = self._pago(n2, metodo='banco_barrio', comprobante='X2')
        self.assertEqual(p.recargo, 0.50)

    def test_recargo_editable(self):
        p = self._pago(self._nov(), metodo='cajero', recargo=1.0)
        self.assertAlmostEqual(p.total, 16.0)

    def test_transferencia_exige_datos_bancarios(self):
        with self.assertRaises(ValidationError):
            self._pago(self._nov(), banco=False)

    def test_cajero_no_exige_cuenta(self):
        p = self._pago(self._nov(), metodo='cajero', banco=False, tipo_cuenta=False,
                       nro_cuenta=False)
        self.assertTrue(p)

    def test_un_solo_pago_por_novedad(self):
        nov = self._nov()
        self._pago(nov)
        with self.assertRaises(UserError):
            self._pago(nov, comprobante='OTRO')

    def test_sin_monto_no_se_paga(self):
        nov = self._nov(monto=0)
        with self.assertRaises(UserError):
            self._pago(nov)

    def test_asistente_no_registra_pagos(self):
        nov = self._nov()
        with self.assertRaises(AccessError):
            self._pago(nov, user=self.asistente)

    def test_contabilidad_no_elimina_pagos_director_si(self):
        nov = self._nov()
        pago = self._pago(nov)
        with self.assertRaises(AccessError):
            pago.with_user(self.conta).unlink()
        pago.with_user(self.director).unlink()
        self.assertEqual(nov.estado_pago, 'pendiente')

    def test_novedad_pagada_no_cambia_monto(self):
        nov = self._nov()
        self._pago(nov)
        with self.assertRaises(UserError):
            nov.write({'monto': 99})

    def test_no_se_cambia_la_novedad_del_pago(self):
        pago = self._pago(self._nov())
        with self.assertRaises(UserError):
            pago.write({'novedad_id': self._nov(fecha=date(2026, 3, 12)).id})

    def test_boton_registrar_pago_abre_formulario_con_datos(self):
        nov = self._nov()
        act = nov.with_user(self.conta).action_registrar_pago()
        self.assertEqual(act['res_model'], 'operaciones.pago')
        self.assertEqual(act['context']['default_novedad_id'], nov.id)
        self.assertEqual(act['context']['default_beneficiario'], 'Carla Cubre')

    def test_boton_falla_si_ya_pagada(self):
        nov = self._nov()
        self._pago(nov)
        with self.assertRaises(UserError):
            nov.action_registrar_pago()

    def test_certificado_absorbe_falto_pagado_conserva_el_pago(self):
        falto = self._nov()
        pago = self._pago(falto)
        cert = self.env['operaciones.novedad'].create({
            'employee_id': self.ana.id, 'tipo': 'descanso_medico', 'fecha': falto.fecha,
            'origen': 'medico_auto',
        })
        self.assertFalse(falto.exists())
        self.assertEqual(pago.novedad_id, cert)
        self.assertEqual(cert.estado_pago, 'pagado')
        self.assertEqual(cert.cubre_id, self.carla)

    def test_onchange_rellena_banco_del_ultimo_pago(self):
        self._pago(self._nov(), nro_cuenta='777')
        nov2 = self._nov(fecha=date(2026, 3, 15))
        form = self.env['operaciones.pago'].new({'novedad_id': nov2.id})
        form._onchange_novedad_id()
        self.assertEqual(form.nro_cuenta, '777')
        self.assertEqual(form.beneficiario, 'Carla Cubre')
        self.assertEqual(form.monto_base, 15.0)

    def test_estado_pendiente_desde_formulario_web(self):
        """El formulario envía estado_pago='no_aplica' explícito."""
        nov = self.env['operaciones.novedad'].create({
            'employee_id': self.ana.id, 'tipo': 'hueca', 'fecha': date(2026, 4, 1),
            'origen': 'central', 'cubre_id': self.carla.id, 'monto': 30.0,
            'tipo_pago': 'guardia_pagada', 'estado_pago': 'no_aplica',
        })
        self.assertEqual(nov.estado_pago, 'pendiente')

    def test_editar_monto_activa_el_pago(self):
        nov = self.env['operaciones.novedad'].create({
            'employee_id': self.ana.id, 'tipo': 'falto', 'fecha': date(2026, 4, 2),
            'origen': 'central', 'cubre_id': self.carla.id,
        })
        self.assertEqual(nov.estado_pago, 'no_aplica')
        nov.write({'monto': 15.0})
        self.assertEqual(nov.estado_pago, 'pendiente')
