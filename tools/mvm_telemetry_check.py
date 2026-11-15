"""Offline tests for replay telemetry terrain and building HP."""
import io
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import mvm_telemetry as telemetry


class TelemetryTest(unittest.TestCase):
    def setUp(self):
        self.g = SimpleNamespace(MAP_SIDE=1, N_TILES=7, TMS=0, WALL_OWNER=0,
            L_LAND=0x8000, L_BLOCKED=0x100034b5, L_WALL=0x100, L_STAIRS=0x800,
            L_CRENEL=0x200, L_MOAT=0x40000000, TICK=0)
        self.t = SimpleNamespace(row_lo=[0], row_hi=[7], row_start=[0],
            logic=[0x8000, 0, 0x8100, 0x8900, 0x8300, 0x40008000, 0x8400],
            building=[0, 0, 0, 0, 0, 0, 1])
        self.cells = {(i, 0): (2*i, 0) for i in range(7)}
        self.owners = bytes([0, 0, 1, 2, 3, 0, 0])

    def test_encoding_and_no_building_ghost(self):
        rows = telemetry.terrain_rows(self.g, self.t, self.cells, self.owners)
        self.assertEqual(rows[0][:14], '..##22CCLLMM..')
        self.assertEqual(len(rows), 400)
        self.assertTrue(all(len(row) == telemetry.GRID_WIDTH for row in rows))

    def test_placement_restrictions_are_not_movement_blockers(self):
        # Farmland and ordinary building flags block placement but not this movement proxy.
        self.t.logic[0] = self.g.L_LAND | 0x4
        self.t.logic[1] = self.g.L_LAND | 0x10000400
        self.t.logic[6] = self.g.L_LAND | 0x80
        rows = telemetry.terrain_rows(self.g, self.t, self.cells, self.owners)
        self.assertEqual(rows[0][:4], '....')
        self.assertEqual(rows[0][12:14], '##')

    def test_camera_stagger_seals_wall(self):
        # The camera walks 200 tiles on even rows, 201 on odd rows. A
        # straight wall shifts columns every other row in this coordinate system.
        extent = []
        for row in range(4):
            nodes = [telemetry.screen_u(row, c) for c in range(200 + row % 2)]
            extent.append((nodes[0], nodes[-1] + 1))
            self.assertTrue(all(u % 2 == row % 2 for u in nodes))
        self.assertEqual(extent, [(2, 401), (1, 402), (2, 401), (1, 402)])
        wall = [(telemetry.screen_u(row, 12 - row // 2), row) for row in range(4)]
        self.assertEqual([u for u, _ in wall], [26, 25, 24, 23])
        from mvm_behaviour import neighbors, enclosed
        self.assertTrue(all(b in neighbors(a) for a, b in zip(wall, wall[1:])))
        # Exercise the camera mapping through a closed diamond, not only an
        # independently constructed idealized screen grid.
        rows = [[" "] * 32 for _ in range(16)]
        for r in range(1, 14):
            for c in range(12):
                u = telemetry.screen_u(r, c)
                rows[r][u:u + 2] = ".."
        ring = [(telemetry.screen_u(r, c), r) for r, c in
                [(5, 4), (6, 4), (7, 4), (8, 4), (9, 4), (8, 5), (7, 6), (6, 5)]]
        for u, v in ring:
            rows[v][u:u + 2] = "11"
        u = telemetry.screen_u(7, 5)
        keep = [1, "keep", 1, u, 7, [[7, u, u + 1]]]
        self.assertTrue(enclosed(["".join(row) for row in rows], [keep], 1)[0])
        u, v = ring[3]
        rows[v][u:u + 2] = ".."
        self.assertFalse(enclosed(["".join(row) for row in rows], [keep], 1)[0])

    def test_slice_changes_and_hp(self):
        g, t = self.g, self.t
        tick = [0]
        g.i32 = lambda pid, addr: tick[0]
        g.Terrain = lambda pid: t
        g.buildings = lambda pid, terrain, names: [dict(id=1, type='keep', owner=1, hp=hp[0], max_hp=100)]
        g.read_state = lambda pid, player: dict(popularity=50, population=10, housing=20, tax=3, stock={'gold': 10})
        hp = [100]
        r = telemetry.Recorder.__new__(telemetry.Recorder)
        r.g, r.pid, r.tick0, r.cell, r.names = g, 42, 0, self.cells, {}
        r.last_b = r.last_terrain = None
        r.data = dict(terrain_layers=[], buildings=[], building_hp=[], economy=[])
        with patch('builtins.open', side_effect=lambda *a, **kw: io.BytesIO(self.owners)):
            r.slice_end()
            tick[0], hp[0] = 200, 90
            r.slice_end()
            tick[0] = 400
            t.logic[2] = g.L_LAND
            r.slice_end()
        self.assertEqual([x[0] for x in r.data['terrain_layers']], [0, 400])
        self.assertEqual(len(r.data['buildings']), 1)
        self.assertEqual(r.data['building_hp'][1], [200, [[1, 90, 100]]])
        self.assertEqual(r.data['terrain_layers'][2-1][1][0][4:6], '..')


if __name__ == '__main__':
    unittest.main()
