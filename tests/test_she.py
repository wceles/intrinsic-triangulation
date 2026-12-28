# Headless tests (no OpenGL) for the Supporting Halfedge Data Structure
# Waldemar Celes
# Tecgraf Institute of PUC-Rio
#
# Main strategy: a perturbed planar mesh, in which the 2D position of every
# intrinsic vertex (original, inserted or displaced) is known exactly.
# This allows checking edge lengths, orientation, supporting information (S, A)
# and point location against reference values.
#
# Run:  python -m pytest tests/ -q     or     python tests/test_she.py

import math
import os
import random
import sys

import numpy as np
import scipy.sparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ds import he, she, she3, utl  # noqa: E402

PEGASUS = os.path.join(ROOT, "data", "pegasus.obj")


# ---------------------------------------------------------------- utilities

def read_obj (filename):
  # minimal OBJ reader (triangular v/f only), avoids depending on potpourri3d
  V, F = [], []
  with open(filename) as f:
    for line in f:
      p = line.split()
      if not p:
        continue
      if p[0] == 'v':
        V.append([float(p[1]), float(p[2]), float(p[3])])
      elif p[0] == 'f':
        F.append([int(q.split('/')[0]) - 1 for q in p[1:4]])
  return V, F


def perturbed_grid (n, seed):
  rnd = random.Random(seed)
  V, F = he.CreateGrid(n, n)
  for c in V:
    if 0 < c[0] < 1 - 1e-9 and 0 < c[1] < 1 - 1e-9:   # fixed boundary
      c[0] += rnd.uniform(-0.3, 0.3) / n
      c[1] += rnd.uniform(-0.3, 0.3) / n
  return he.Mesh(V, F)


def make_tracked (base):
  # subclass that records the 2D position of inserted and displaced vertices
  class Tracked(base):
    def __init__ (self, HE, P, **kw):
      self.P = P
      self.cap = {}
      super().__init__(HE, **kw)

    def t_refine (self, h0, uvw, eset, tset):
      a = self.H[h0][0]; b = self.H[self.next(h0)][0]; c = self.H[self.previous(h0)][0]
      P = self.P
      P.append([P[a][0]*uvw[0] + P[b][0]*uvw[1] + P[c][0]*uvw[2],
                P[a][1]*uvw[0] + P[b][1]*uvw[1] + P[c][1]*uvw[2]])
      return super().t_refine(h0, uvw, eset, tset)

    def e_refine (self, h0, s, eset, tset):
      a = self.H[h0][0]; b = self.H[self.next(h0)][0]
      P = self.P
      n = len(self.V)
      v = super().e_refine(h0, s, eset, tset)
      if v is not None and len(self.V) > n:
        P.append([(1-s)*P[a][0] + s*P[b][0], (1-s)*P[a][1] + s*P[b][1]])
      return v

    def move_all_images (self, v, hlist, v0, plist):
      self.cap = {'v': v, 'w0': self.H[self.next(hlist[0])][0], 'v0': list(v0)}
      return super().move_all_images(v, hlist, v0, plist)

    def displace_tracked (self, v):
      self.cap = {}
      if self.vertex_displacement(v):
        P = self.P
        w0 = self.cap['w0']; v0 = self.cap['v0']
        d = [P[w0][0]-P[v][0], P[w0][1]-P[v][1]]
        l = math.hypot(*d); d = [d[0]/l, d[1]/l]
        P[v] = [P[v][0] + v0[0]*d[0] - v0[1]*d[1], P[v][1] + v0[0]*d[1] + v0[1]*d[0]]
        return True
      return False
  return Tracked


def planar_mesh (base=she.IntrinsicMesh, n=10, seed=2):
  m = perturbed_grid(n, seed)
  P = [list(c[:2]) for c in m.C]
  return m, make_tracked(base)(m, P)


# ----------------------------------------------------------- planar checks

def max_length_error (im):
  P = im.P
  err = 0
  for e, (h0, h1) in enumerate(im.E):
    a = im.H[h0][0]; b = im.H[im.next(h0)][0]
    err = max(err, abs(im.L[e] - utl.distance(P[a], P[b])))
  return err


def count_inverted (im):
  P = im.P
  return sum(1 for t in range(len(im.T))
             if utl.orient(*[P[v] for v in im.t_get_inc(t)]) <= 0)


def supporting_info_error (m, im, S, A, te_of):
  # S must be the first halfedge clockwise from the extrinsic halfedge,
  # and A the angle (in (-pi,0]) between them
  P = im.P
  err = 0; notfirst = 0
  for k in range(len(S)):
    he0 = te_of(k)
    h = S[k]; v = im.H[h][0]; w = im.H[im.next(h)][0]
    ve = m.H[he0][0]; we = m.H[m.next(he0)][0]
    assert v == ve
    de = math.atan2(P[we][1]-P[ve][1], P[we][0]-P[ve][0])
    di = math.atan2(P[w][1]-P[v][1], P[w][0]-P[v][0])
    phi = (di - de + math.pi) % (2*math.pi) - math.pi
    if phi > 1e-9:
      phi -= 2*math.pi
    err = max(err, abs(phi - A[k]))
    hn = im.mate(im.previous(h))     # next counter-clockwise
    if hn != -1:
      wn = im.H[im.next(hn)][0]
      dn = math.atan2(P[wn][1]-P[v][1], P[wn][0]-P[v][0])
      phin = (dn - de + math.pi) % (2*math.pi) - math.pi
      if phin < -1e-9 and phin > A[k]:
        notfirst += 1
  return err, notfirst


def point_location_errors (m, im, n=2000, seed=7):
  rnd = random.Random(seed)
  P = im.P
  bad = 0
  for _ in range(n):
    te = rnd.randrange(len(m.T))
    u = rnd.random(); v = rnd.random()*(1-u); uvw = [u, v, 1-u-v]
    a, b, c = m.t_get_inc(te)
    p = [P[a][0]*u + P[b][0]*v + P[c][0]*(1-u-v), P[a][1]*u + P[b][1]*v + P[c][1]*(1-u-v)]
    h0, uvw_i = im.te_point_location(te, uvw)
    idx = (im.H[h0][0], im.H[im.next(h0)][0], im.H[im.previous(h0)][0])
    q = [sum(P[i][0]*w for i, w in zip(idx, uvw_i)), sum(P[i][1]*w for i, w in zip(idx, uvw_i))]
    if utl.distance(p, q) > 1e-7 or min(uvw_i) < -1e-7:
      bad += 1
  return bad


def common_subdivision_area (cl):
  s = 0
  for tri in cl:
    a, b, c = map(np.array, tri)
    s += np.linalg.norm(np.cross(b-a, c-a)) / 2
  return s


def extrinsic_area (m):
  return sum(m.t_area(t) for t in range(len(m.T)))


def assert_planar_state (m, im, tag):
  assert max_length_error(im) < 1e-12, tag
  assert count_inverted(im) == 0, tag
  if isinstance(im, she3.IntrinsicMesh):
    err, nf = supporting_info_error(m, im, im.S, im.A, lambda k: k)
  else:
    err, nf = supporting_info_error(m, im, im.S, im.A, lambda k: m.T[k])
  assert err < 1e-12 and nf == 0, tag
  assert point_location_errors(m, im) == 0, tag


# ------------------------------------------------------------------- tests

def _planar_pipeline (base):
  m, im = planar_mesh(base)
  im.delaunay()
  assert_planar_state(m, im, "delaunay")
  im.chew93(30*math.pi/180)
  im.check_consistency()
  assert im.get_angle_min() >= 30*math.pi/180 - 1e-9
  assert_planar_state(m, im, "chew93")
  moved = sum(im.displace_tracked(v) for v in range(len(m.V), len(im.V)))
  assert moved > 0
  assert_planar_state(m, im, "displacement")
  im.delaunay()
  assert_planar_state(m, im, "displacement+delaunay")
  return m, im


def test_planar_pipeline_she ():
  _planar_pipeline(she.IntrinsicMesh)


def test_planar_pipeline_she3 ():
  _planar_pipeline(she3.IntrinsicMesh)


def test_common_subdivision_planar ():
  m, im = _planar_pipeline(she.IntrinsicMesh)
  mark = [-1]*len(im.T)
  for te in range(len(m.T)):
    trace = im.collect_overlapping_triangles(te, im.te_flatten(te), mark)
    ts = [t for t, _ in trace]
    assert len(ts) == len(set(ts)), "duplicated triangle in the trace"
  el, il, cl = im.generate_common_subdivision()
  assert abs(common_subdivision_area(cl) - extrinsic_area(m)) < 1e-9
  assert set(il) == set(range(len(im.T)))


def test_refine_mesh_terminates_planar ():
  m, im = planar_mesh(she.IntrinsicMesh)
  im.delaunay()
  im.refine_mesh(30*math.pi/180)
  im.check_consistency()
  assert_planar_state(m, im, "refine_mesh")
  assert len(im.V) < 2000, "runaway refinement"


def test_laplacian_border_she_vs_she3 ():
  m = perturbed_grid(8, 3)
  a = she.IntrinsicMesh(m); b = she3.IntrinsicMesh(m)
  La = a.LaplacianMatrix().tocsr(); Lb = b.LaplacianMatrix().tocsr()
  D = np.array([a.cot_area(a.v_ring1_he(i)) for i in range(len(a.V))])
  assert abs(scipy.sparse.diags(D) @ La - Lb).max() < 1e-9


def test_l_max ():
  im = she.IntrinsicMesh(perturbed_grid(6, 1))
  assert im.l_max() == max(im.L)


def test_data_transfer_without_shared_vertices ():
  m = perturbed_grid(6, 1)
  im = she.IntrinsicMesh(m)
  random.seed(0)   # he.generate_random_points uses the random module
  x = im.data_transfer(np.ones(len(im.V)), f=30.0, use_v=False)   # high f: every vertex covered
  assert x.shape == (len(m.V),)
  assert np.max(np.abs(x - 1)) < 1e-3   # lsqr tolerance (atol/btol 1e-6)


def test_he_border_utilities ():
  m = perturbed_grid(6, 1)
  n = m.v_smooth_normal(0)           # corner vertex (border)
  assert abs(abs(n[2]) - 1) < 1e-12
  n = m.v_smooth_normal(1)           # border vertex (not a corner)
  assert abs(abs(n[2]) - 1) < 1e-12
  try:
    he.Mesh([[0,0,0],[1,0,0],[0,1,0],[0,0,1]], [[0,1,2],[0,1,3],[1,0,3]])
    assert False, "sew should reject an edge with 3 uses"
  except ValueError:
    pass
  mm = he.Mesh()
  assert mm.addvertex(0, 0, 0) == 0 and mm.addvertex(1, 0, 0) == 1
  assert abs(m.t_area(0) - utl.area(m.C[m.H[m.T[0]][0]][:2], m.C[m.H[m.next(m.T[0])][0]][:2], m.C[m.H[m.previous(m.T[0])][0]][:2])) < 1e-12


def test_degenerate_triangles_do_not_raise ():
  m = perturbed_grid(6, 1)
  im = she.IntrinsicMesh(m)
  e = im.t_get_edges(0)
  im.L[e[2]] = im.L[e[0]] + im.L[e[1]] + 1e-12   # collinear triangle
  im.point_location([0.1, 0.1], im.T[0], 0.0)
  im.compute_flattern([0, 0], im.T[0], 0.0)
  assert utl.circumcenter([0,0], [1,0], [2,0]) == utl.barycenter([0,0], [1,0], [2,0])


def test_theap_invalidates_narrow ():
  m = perturbed_grid(6, 1)
  im = she.IntrinsicMesh(m)
  hp = she.THeap(im, math.pi)           # all triangles enter
  t = hp.heap[0][2]
  im.narrow[im.t_get_inc(t)[0]] = True  # t becomes 'narrow'
  hp.insert_if(t)
  popped = []
  while True:
    tt, _, _ = hp.pop()
    if tt is None:
      break
    popped.append(tt)
  assert t not in popped


def test_pegasus_pipeline ():
  V, F = read_obj(PEGASUS)
  m = he.Mesh(V, F)
  A_e = extrinsic_area(m)
  for base in (she.IntrinsicMesh, she3.IntrinsicMesh):
    im = base(m, 1e-10)
    im.delaunay()
    im.chew93(25*math.pi/180)
    im.check_consistency()
    assert im.get_angle_min() >= 25*math.pi/180 - 1e-6
    # cone angle preserved at shared vertices; 2pi at inserted ones
    for v in range(len(m.V)):
      assert abs(im.v_angle(v) - sum(m.h_angle(h) for h in m.adj_vh(v))) < 1e-9
    for v in range(len(m.V), len(im.V)):
      assert abs(im.v_angle(v) - 2*math.pi) < 1e-9
    assert abs(sum(im.h_area(h) for h in im.T) - A_e) < 1e-6
    el, il, cl = im.generate_common_subdivision()
    assert abs(common_subdivision_area(cl) - A_e) < 1e-6
    sol = im.HeatDiffusion({0: 1.0}, 1e4/im.l_average()**4)
    assert 0 <= sol.min() <= sol.max() <= 1 + 1e-9
    x = im.data_transfer(sol)
    assert x.shape == (len(m.V),)


def test_pegasus_refine_mesh ():
  V, F = read_obj(PEGASUS)
  im = she.IntrinsicMesh(he.Mesh(V, F), 1e-10)
  im.delaunay()
  im.refine_mesh(25*math.pi/180)
  im.check_consistency()
  assert im.get_angle_min() >= 25*math.pi/180 - 1e-6


def test_she3_vector_functions ():
  V, F = read_obj(PEGASUS)
  m = he.Mesh(V, F)
  a = she.IntrinsicMesh(m, 1e-10); b = she3.IntrinsicMesh(m, 1e-10)
  for im in (a, b):
    im.delaunay()
  t = 1.0
  D = np.array([b.cot_area(b.adj_vh(v)) for v in range(len(b.V))])
  assert abs(scipy.sparse.diags(D) @ a.DiffusionMatrix(t).tocsr() - b.DiffusionMatrix(t).tocsr()).max() < 1e-9
  Mv = b.VectorDiffusionMatrix(t).tocsr(); Lc = b.ConnectionLaplacianMatrix().tocsr()
  mass = (Mv.diagonal() + t*Lc.diagonal()).real
  assert np.max(np.abs(mass - D)) < 1e-12
  for v in range(0, len(m.V), 97):
    th = b.transfer_angle(v)
    assert -1 < th < 1 + 1e-9   # phi/Theta + sum of angles/Theta


if __name__ == "__main__":
  import inspect
  tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and inspect.isfunction(f)]
  failed = 0
  for n, f in tests:
    try:
      f(); print("ok  ", n)
    except Exception as e:
      failed += 1; print("FAIL", n, "->", type(e).__name__, e)
  sys.exit(1 if failed else 0)
