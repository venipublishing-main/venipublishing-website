"""Audit static HTML against the homepage identity registry. No server required."""
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
import unittest
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
SITE = 'https://venipublishing.co.za'
FAMILIES = {'flow': ['reserve', 'performance', 'grid'],
            'mythos': ['version-09'], 'ludus': ['novem', 'motus']}
NEW = 'flow reserve performance grid ludus novem motus arcana capture sonora ars worldframe'.split()


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.tags = []
        self.ids = set()
        self.links = []
        self.refs = []
        self.emblems = {}
        self.anchor = None
        self.feed(path.read_text(encoding='utf-8'))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append((tag, a))
        if 'id' in a:
            self.ids.add(a['id'])
        if tag == 'a':
            self.anchor = a
            self.links.append(a.get('href'))
        if tag == 'img' and self.anchor is not None:
            key = self.anchor.get('data-id') or self.anchor.get('data-identity')
            if key:
                self.emblems[key] = (self.anchor['href'], a['src'])
        for prop in ('src', 'href', 'poster'):
            if prop in a:
                self.refs.append(a[prop])

    def handle_endtag(self, tag):
        if tag == 'a':
            self.anchor = None

    def attrs(self, tag):
        return [a for t, a in self.tags if t == tag]


@lru_cache(None)
def page(route):
    return Page(ROOT / route.lstrip('/') / 'index.html')


class Navigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.options = page('/').attrs('option')
        cls.registry = {o['value']: o for o in cls.options}
        cls.routes = {k: o['data-href'] for k, o in cls.registry.items()}

    def test_hierarchy(self):
        self.assertEqual(len(self.options), 20)
        self.assertEqual(len(set(self.routes.values())), 20)
        self.assertEqual(self.routes['publishing'], '/')
        self.assertEqual(self.routes['version-09'], '/mythos/version-0-9/')
        parents = {k: o['data-parent'] for k, o in self.registry.items()}
        self.assertEqual(parents['publishing'], '')
        for key, members in FAMILIES.items():
            self.assertEqual([i for i, p in parents.items() if p == key], members)
        for key, route in self.routes.items():
            with self.subTest(key=key):
                chain = []
                node = key
                while node:
                    self.assertNotIn(node, chain)
                    chain.append(node)
                    node = parents[node]
                self.assertEqual(chain[-1], 'publishing')
                if key != 'publishing':
                    owner = next((p for p, ids in FAMILIES.items() if key in ids), 'publishing')
                    self.assertEqual(parents[key], owner)
                    slug = 'version-0-9' if key == 'version-09' else key
                    self.assertEqual(route, self.routes[owner] + slug + '/')
                page(route)

    def test_directory_and_explorer(self):
        for route, attr in [('/', 'data-identity'), ('/platforms/', 'data-id')]:
            p = page(route)
            self.assertEqual(len([a for a in p.attrs('a') if attr in a]), 20)
            self.assertEqual(set(p.emblems), set(self.routes))
            for k, dest in self.routes.items():
                target = '/platforms/' if route == '/' and k == 'publishing' else dest
                self.assertEqual(p.emblems[k], (target, self.registry[k]['data-image']))
        self.assertIn('#veni-reserve', page('/').links)
        self.assertNotIn(None, page('/').links)

    def test_new_pages(self):
        urls = {node.text for node in ElementTree.parse(ROOT / 'sitemap.xml').iterfind('.//{*}loc')}
        self.assertFalse(any(u.startswith(SITE + '/account/') for u in urls))
        for k in NEW:
            route = self.routes[k]
            p = page(route)
            owner = self.registry[k]['data-parent']
            with self.subTest(route=route):
                self.assertIn(SITE + route, urls)
                self.assertEqual([a['href'] for a in p.attrs('link') if a['rel'] == 'canonical'], [SITE + route])
                self.assertEqual(len(p.attrs('h1')), 1)
                self.assertIn(self.registry[k]['data-image'], p.refs)
                self.assertIn('/platforms/', p.links)
                self.assertGreaterEqual(p.links.count(self.routes[owner]), 2)
                expected = FAMILIES.get(k, [i for i in FAMILIES.get(owner, []) if i != k])
                self.assertEqual(list(p.emblems), expected)
                for i in expected:
                    self.assertEqual(p.emblems[i], (self.routes[i], self.registry[i]['data-image']))
                self.assertFalse(p.attrs('form'))

    def test_internal_resources(self):
        for route in ['/', '/platforms/'] + [self.routes[i] for i in NEW]:
            for ref in page(route).refs:
                url = urlsplit(urljoin(SITE + route, ref))
                if url.hostname != 'venipublishing.co.za':
                    continue
                with self.subTest(route=route, ref=ref):
                    dest = ROOT / unquote(url.path).lstrip('/')
                    if dest.is_dir():
                        dest = dest / 'index.html'
                    self.assertTrue(dest.is_file(), str(dest))
                    if url.fragment:
                        self.assertIn(unquote(url.fragment), Page(dest).ids)


if __name__ == '__main__':
    unittest.main()
