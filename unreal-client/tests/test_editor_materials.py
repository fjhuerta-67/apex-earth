"""Offline commandlet contract tests, not a replacement for compiling UE shaders."""

from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'prepare_editor.py'


class Object:
    def __init__(self, name='', kind=None):
        self.name, self.kind = name, kind
        self.properties, self.tags, self.inputs = {}, {}, {}

    def set_editor_property(self, key, value):
        self.properties[key] = value


class Texture(Object):
    def get_name(self):
        return self.name

    def blueprint_get_size_x(self):
        return self.width


class MaterialTest(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        (root / 'scripts').mkdir()
        (root / 'scripts' / SCRIPT.name).write_bytes(SCRIPT.read_bytes())
        (root / 'Content/Maps').mkdir(parents=True)
        (root / 'Content/Maps/ApexEarthMain.umap').touch()
        self.art = root / 'Art/Surfaces'
        self.art.mkdir(parents=True)
        for name in ('Asphalt', 'Concrete'):
            for channel in ('Color', 'NormalDX', 'Roughness'):
                # Stub imports read the test width, never decode image files.
                (self.art / f'T_{name}_{channel}.jpg').write_bytes(b'4096')

        self.white = Texture('WhiteSquareTexture')
        self.assets = {'/Engine/EngineResources/WhiteSquareTexture': self.white}
        ue = self.ue = MagicMock()
        ue.Material, ue.Texture2D, ue.AssetImportTask = Object, Texture, Object
        ue.Paths.convert_relative_path_to_full.return_value = str(root)
        library = ue.EditorAssetLibrary
        library.does_asset_exist.side_effect = self.assets.__contains__
        library.load_asset.side_effect = self.assets.__getitem__
        library.get_metadata_tag.side_effect = lambda a, tag: a.tags.get(tag)
        library.set_metadata_tag.side_effect = lambda a, tag, v: a.tags.update({tag: v})
        tools = ue.AssetToolsHelpers.get_asset_tools.return_value
        tools.create_asset.side_effect = lambda name, path, cls, _: self.assets.setdefault(f'{path}/{name}', cls(name))
        tools.import_asset_tasks.side_effect = self.import_tasks
        edit = ue.MaterialEditingLibrary
        edit.delete_all_material_expressions.side_effect = lambda m: m.inputs.clear()
        edit.create_material_expression.side_effect = lambda m, kind: Object(m, kind)
        edit.connect_material_expressions.side_effect = lambda node, _, dest, pin: self.connect(node, dest, pin)
        edit.connect_material_property.side_effect = lambda node, _, prop: self.connect(node, node.name, prop)
        with patch.dict(sys.modules, unreal=ue):
            self.prepare = runpy.run_path(str(SCRIPT))['main']

    def import_tasks(self, tasks):
        task, = tasks
        source = Path(task.properties['filename'])
        target = f"{task.properties['destination_path']}/{source.stem}"
        self.assertEqual(task.properties['replace_existing'], target in self.assets)
        tex = Texture(source.stem)
        tex.width = int(source.read_bytes())
        self.assets[target] = tex
        task.get_objects = lambda: [tex]

    def connect(self, node, dest, pin):
        self.assertNotIn(pin, dest.inputs)
        dest.inputs[pin] = node
        return True

    def nodes(self, name):
        material = self.assets[f'/Game/Materials/M_{name}']
        self.assertTrue(material.properties['used_with_instanced_static_meshes'])
        pending = list(material.inputs.values())
        result = set()
        while pending:
            node = pending.pop()
            if node not in result:
                pending.extend(node.inputs.values())
                result.add(node)
        return result

    def test_material_contract_and_sample_budget(self):
        self.prepare()
        ue = self.ue
        for name, count in {'Asphalt': 4, 'Concrete': 3, 'Curb': 2, 'RoadPaint': 2,
                            'Terrain': 2, 'Paint': 1, 'Catalog': 1, 'Glass': 0,
                            'Steel': 0, 'Solid': 0, 'Lamp': 0}.items():
            with self.subTest(name=name):
                nodes = self.nodes(name)
                kinds = [n.kind for n in nodes]
                self.assertNotIn(ue.MaterialExpressionNoise, kinds)
                samples = kinds.count(ue.MaterialExpressionTextureSample)
                samples += kinds.count(ue.MaterialExpressionTextureSampleParameter2D)
                self.assertEqual(samples, count)
                params = {n.properties.get('parameter_name') for n in nodes}
                self.assertEqual('Wetness' in params, name in ('Asphalt', 'Curb', 'RoadPaint'))
                self.assertEqual('Glow' in params, name == 'Lamp')
                self.assertEqual('Livery' in params, name == 'Catalog')
                self.assertEqual('Tint' in params, name != 'Terrain')
                if name in ('Asphalt', 'Terrain', 'Paint'):
                    self.assertIn(ue.MaterialExpressionPixelDepth, kinds)
                if name == 'Terrain':
                    self.assertIn(ue.MaterialExpressionVertexColor, kinds)

    def test_catalog_livery_without_scans(self):
        self.art.rename(self.art.with_name('offline'))
        self.prepare()
        ue = self.ue
        catalog = self.assets['/Game/Materials/M_Catalog']
        rgb = catalog.inputs[ue.MaterialProperty.MP_BASE_COLOR]
        self.assertIs(rgb.kind, ue.MaterialExpressionMultiply)
        livery = rgb.inputs['A']
        self.assertIs(livery.kind, ue.MaterialExpressionTextureSampleParameter2D)
        self.assertIs(livery.properties['texture'], self.white)
        self.assertEqual(livery.properties['parameter_name'], 'Livery')
        self.assertEqual(livery.properties['const_coordinate'], 0)
        self.assertIs(livery.properties['sampler_type'], ue.MaterialSamplerType.SAMPLERTYPE_COLOR)
        self.assertEqual(rgb.inputs['B'].properties['parameter_name'], 'Tint')
        self.assertNotIn(ue.MaterialProperty.MP_OPACITY, catalog.inputs)
        self.assertIn(ue.MaterialProperty.MP_ROUGHNESS, catalog.inputs)

    def test_switch_kit_same_names_and_recover_missing_input(self):
        self.prepare()
        library = self.ue.EditorAssetLibrary
        library.save_loaded_asset.reset_mock()
        self.prepare()
        library.save_loaded_asset.assert_not_called()
        color = self.art / 'T_Asphalt_Color.jpg'
        for data, mip in [(b'1024', 4), (b'01024', 4), (b'4096', 6)]:
            # Different bytes at unchanged dimensions also invalidate dependents.
            color.write_bytes(data)
            library.save_loaded_asset.reset_mock()
            self.prepare()
            saved = {call.args[0].name for call in library.save_loaded_asset.call_args_list}
            self.assertEqual(saved, {'T_Asphalt_Color', 'M_Asphalt', 'M_Terrain', 'M_Curb', 'M_RoadPaint'})
            for name in ('Asphalt', 'Terrain', 'Curb', 'RoadPaint'):
                mips = [n.properties['const_mip_value'] for n in self.nodes(name) if 'const_mip_value' in n.properties]
                self.assertEqual(mips, [mip])
        color.rename(color.with_suffix('.offline'))
        self.prepare()
        for name in ('Asphalt', 'Curb', 'RoadPaint', 'Terrain', 'Paint'):
            self.assertFalse(any(n.kind is self.ue.MaterialExpressionTextureSample for n in self.nodes(name)))
        color.with_suffix('.offline').rename(color)
        self.prepare()
        self.assertTrue(any(n.kind is self.ue.MaterialExpressionTextureSample for n in self.nodes('Asphalt')))


if __name__ == '__main__':
    unittest.main()
