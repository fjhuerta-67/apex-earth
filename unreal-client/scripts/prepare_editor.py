"""UE 5.5 Python commandlet: generate the empty startup map and runtime materials.

Run before cooking, not from an interactive Editor session. See docs/Surfaces.md.
This script is offline; all imports come from the project's Art/Surfaces directory.
"""

import hashlib
from pathlib import Path

import unreal as ue


MAP = '/Game/Maps/ApexEarthMain'
MATERIALS = '/Game/Materials'
TEXTURES = '/Game/Materials/Surfaces'
PROJECT = Path(ue.Paths.convert_relative_path_to_full(ue.Paths.project_dir()))
ASSETS = ue.EditorAssetLibrary
TOOLS = ue.AssetToolsHelpers.get_asset_tools()
EDIT = ue.MaterialEditingLibrary
MP = ue.MaterialProperty
OWNER = 'ApexEarthGenerator'
STAMP = 'ApexEarthVersion'
CHANNELS = {
    'Color': (ue.TextureCompressionSettings.TC_DEFAULT, ue.MaterialSamplerType.SAMPLERTYPE_COLOR),
    'NormalDX': (ue.TextureCompressionSettings.TC_NORMALMAP, ue.MaterialSamplerType.SAMPLERTYPE_NORMAL),
    'Roughness': (ue.TextureCompressionSettings.TC_MASKS, ue.MaterialSamplerType.SAMPLERTYPE_MASKS),
}


def configure(obj, **properties):
    for key, value in properties.items():
        obj.set_editor_property(key, value)


def blank_map():
    # EditorAssetLibrary does not manage levels. Never replace an existing map.
    filename = PROJECT / 'Content' / (MAP.removeprefix('/Game/') + '.umap')
    if filename.is_file():
        ue.log(f'Keeping existing map: {MAP}')
        return
    io = ue.EditorLoadingAndSavingUtils
    if io.get_dirty_map_packages() or filename.with_suffix('.uasset').exists():
        raise RuntimeError(f'Cannot safely create {MAP}; check unsaved maps and name conflicts.')
    filename.parent.mkdir(parents=True, exist_ok=True)
    world = io.new_blank_map(False)
    if not world or not io.save_map(world, MAP) or not filename.is_file():
        raise RuntimeError(f'Could not save the blank level {MAP}')


def load_generated(path, expected_class):
    if not ASSETS.does_asset_exist(path):
        return None
    asset = ASSETS.load_asset(path)
    if not isinstance(asset, expected_class) or ASSETS.get_metadata_tag(asset, OWNER) != 'prepare_editor':
        raise RuntimeError(f'Refusing to replace an unrecognized asset: {path}')
    return asset


def save(asset, stamp):
    ASSETS.set_metadata_tag(asset, OWNER, 'prepare_editor')
    ASSETS.set_metadata_tag(asset, STAMP, stamp)
    if not ASSETS.save_loaded_asset(asset, False):
        raise RuntimeError(f'Failed to save {asset}')


def import_texture(source, channel):
    path = f'{TEXTURES}/{source.stem}'
    texture = load_generated(path, ue.Texture2D)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if texture and ASSETS.get_metadata_tag(texture, STAMP) == digest:
        return texture

    # The filename supplies the asset name under both Interchange and legacy import.
    task = ue.AssetImportTask()
    configure(task, automated=True, filename=str(source), destination_path=TEXTURES,
              replace_existing=texture is not None, save=False)
    TOOLS.import_asset_tasks([task])
    imported = task.get_objects()
    if len(imported) != 1 or not isinstance(imported[0], ue.Texture2D) or imported[0].get_name() != source.stem:
        raise RuntimeError(f'Failed to import {source} as {path}')
    texture = imported[0]
    configure(texture, compression_settings=CHANNELS[channel][0], srgb=(channel == 'Color'),
              virtual_texture_streaming=False, flip_green_channel=False)
    save(texture, digest)
    return texture


def load_scan(surface):
    files = {ch: PROJECT / 'Art' / 'Surfaces' / f'T_{surface}_{ch}.jpg' for ch in CHANNELS}
    if not all(path.is_file() for path in files.values()):
        ue.log_warning(f'Incomplete {surface} scan; using procedural materials. Restore the kit’s Art/Surfaces files.')
        return {}
    return {ch: import_texture(path, ch) for ch, path in files.items()}


class Graph:
    """Build standard UE expressions, treating failed connections as build failures."""

    def __init__(self, material):
        self.material = material

    def node(self, kind, inputs=None, **properties):
        result = EDIT.create_material_expression(self.material, kind)
        if not result:
            raise RuntimeError(f'Could not create {kind} in {self.material}')
        configure(result, **properties)
        for pin, value in (inputs or {}).items():
            if not EDIT.connect_material_expressions(value, '', result, pin):
                raise RuntimeError(f'Could not connect {kind}.{pin} in {self.material}')
        return result

    def color(self, r, g, b):
        return self.node(ue.MaterialExpressionConstant3Vector, constant=ue.LinearColor(r, g, b, 1.0))

    def tint(self, r, g, b):
        return self.node(ue.MaterialExpressionVectorParameter, parameter_name='Tint',
                         default_value=ue.LinearColor(r, g, b, 1.0))

    def multiply(self, a, b):
        if isinstance(b, float):
            return self.node(ue.MaterialExpressionMultiply, {'A': a}, const_b=b)
        return self.node(ue.MaterialExpressionMultiply, {'A': a, 'B': b})

    def smooth(self, value, low, high):
        return self.node(ue.MaterialExpressionSmoothStep, {'Value': value}, const_min=low, const_max=high)

    def channel(self, value, mask):
        return self.node(ue.MaterialExpressionComponentMask, {'': value},
                         r='r' in mask, g='g' in mask, b='b' in mask, a=False)

    def sample(self, scan, channel, coordinates=None, mip=None):
        inputs = {'': coordinates} if coordinates is not None else {}
        options = {}
        if mip is not None:
            options.update(mip_value_mode=ue.TextureMipValueMode.TMVM_MIP_LEVEL,
                           const_mip_value=mip, automatic_view_mip_bias=False)
        pixel = self.node(ue.MaterialExpressionTextureSample, inputs, texture=scan[channel],
                          sampler_type=CHANNELS[channel][1], **options)
        return self.channel(pixel, 'r') if channel == 'Roughness' else pixel

    def wetness(self):
        parameter = self.node(ue.MaterialExpressionScalarParameter, parameter_name='Wetness',
                              default_value=0.0, slider_min=0.0, slider_max=1.0)
        return self.node(ue.MaterialExpressionSaturate, {'': parameter})

    def near(self, start_cm, end_cm):
        depth = self.node(ue.MaterialExpressionPixelDepth)
        return self.node(ue.MaterialExpressionOneMinus, {'': self.smooth(depth, start_cm, end_cm)})

    def micro_normal(self, scan, strength):
        normal = self.mix(self.color(0.0, 0.0, 1.0), self.sample(scan, 'NormalDX'), strength)
        self.output(MP.MP_NORMAL, self.node(ue.MaterialExpressionNormalize, {'': normal}))

    def mix(self, a, b, alpha):
        return self.node(ue.MaterialExpressionLinearInterpolate, {'A': a, 'B': b, 'Alpha': alpha})

    def ramp(self, a, b, alpha):
        return self.node(ue.MaterialExpressionLinearInterpolate, {'Alpha': alpha}, const_a=a, const_b=b)

    def output(self, prop, value):
        if isinstance(value, float):
            value = self.node(ue.MaterialExpressionConstant, r=value)
        if not EDIT.connect_material_property(value, '', prop):
            raise RuntimeError(f'Could not connect {prop} in {self.material}')


def macro_variation(g, scan):
    """One broad world-space lookup shared spatially by road, stripes and verge."""
    if not scan:
        return g.node(ue.MaterialExpressionNoise, scale=0.0016, levels=1, quality=1,
                      output_min=0.0, output_max=1.0)
    # UV0 differs on lines, curbs and road. Anchor this layer in world centimetres
    # instead, with repeats unrelated to the 4 m road tile. Lock to a ~64px mip
    # across kits so wet patches don't move as the camera changes distance.
    xy = g.channel(g.node(ue.MaterialExpressionWorldPosition), 'rg')
    scale = g.node(ue.MaterialExpressionConstant2Vector, r=1 / 2770.0, g=1 / 4310.0)
    mip = max(0, scan['Color'].blueprint_get_size_x().bit_length() - 7)
    broad = g.sample(scan, 'Color', g.multiply(xy, scale), mip)
    # 64px asphalt green in linear light: mean 0.162, standard deviation ~0.010.
    return g.smooth(g.channel(broad, 'g'), 0.148, 0.175)


def wheel_paths(g, variation):
    # RoadRow writes signed lateral metres / 4 to U. Subtle nominal wear bands,
    # not tire decals: 1.68 m between tracks with ~6 cm of lateral wander.
    u = g.channel(g.node(ue.MaterialExpressionTextureCoordinate), 'r')
    phase = g.node(ue.MaterialExpressionAdd, {'A': g.multiply(u, 4.0 / 1.68),
                                           'B': g.ramp(-0.036, 0.036, variation)})
    repeat = g.node(ue.MaterialExpressionFrac, {'': phase})
    offset = g.node(ue.MaterialExpressionSubtract, {'A': repeat}, const_b=0.5)
    width = g.node(ue.MaterialExpressionAbs, {'': offset})
    return g.node(ue.MaterialExpressionOneMinus, {'': g.smooth(width, 0.043, 0.164)})


def water_film(g, variation):
    # A continuous damp base with deeper pools in the dark low-frequency areas.
    return g.multiply(g.wetness(), g.ramp(1.0, 0.55, variation))


def pavement(g, name, scan):
    if scan:
        color = g.sample(scan, 'Color')
        roughness = g.sample(scan, 'Roughness')
    else:
        grain = g.node(ue.MaterialExpressionNoise, scale=0.65, levels=2, quality=1,
                       output_min=0.0, output_max=1.0)
        if name == 'Asphalt':
            color = g.mix(g.color(0.08, 0.08, 0.08), g.color(0.20, 0.21, 0.21), grain)
        else:
            color = g.mix(g.color(0.28, 0.27, 0.25), g.color(0.51, 0.49, 0.46), grain)
        roughness = g.ramp(0.56, 0.85, grain)

    if name == 'Asphalt':
        variation = macro_variation(g, scan)
        wheels = wheel_paths(g, variation)
        film = g.multiply(water_film(g, variation), g.ramp(1.0, 0.77, wheels))
        color = g.multiply(color, g.ramp(0.93, 1.07, variation))
        color = g.multiply(color, g.ramp(1.0, 0.935, wheels))
        color = g.multiply(color, g.ramp(0.64, 0.29, film))
        polished = g.multiply(roughness, g.ramp(1.0, 0.93, wheels))
        dry = g.node(ue.MaterialExpressionMax, {'A': polished}, const_b=0.39)
        roughness = g.node(ue.MaterialExpressionLinearInterpolate, {'A': dry, 'Alpha': film}, const_b=0.095)
        # UE's dielectric F0 is 0.08 * Specular; water is close to 0.02.
        g.output(MP.MP_SPECULAR, g.ramp(0.50, 0.255, film))
        if scan:
            strength = g.multiply(g.ramp(0.89, 0.15, film), g.near(800.0, 5500.0))
            g.micro_normal(scan, strength)
    elif scan:
        g.output(MP.MP_NORMAL, g.sample(scan, 'NormalDX'))
    g.output(MP.MP_BASE_COLOR, g.multiply(color, g.tint(1.0, 1.0, 1.0)))
    g.output(MP.MP_ROUGHNESS, roughness)


def road_paint(g, scan, curb):
    color = g.tint(1.0, 1.0, 1.0)
    if curb:
        # V increases along the circuit. One red/white pair per metre.
        v = g.channel(g.node(ue.MaterialExpressionTextureCoordinate), 'g')
        wave = g.node(ue.MaterialExpressionSine, {'': v}, period=1.0)
        stripe = g.mix(g.color(0.72, 0.70, 0.64), g.color(0.57, 0.017, 0.012),
                       g.smooth(wave, -0.04, 0.04))
        color = g.multiply(color, stripe)
    variation = macro_variation(g, scan)
    film = water_film(g, variation)
    if scan:
        xy = g.channel(g.node(ue.MaterialExpressionWorldPosition), 'rg')
        grain = g.sample(scan, 'Roughness', g.multiply(xy, 1 / 225.0))
        color = g.multiply(color, g.ramp(0.90, 1.03, grain))
    else:
        grain = variation
    dry = g.ramp(0.45, 0.66, grain)
    g.output(MP.MP_BASE_COLOR, g.multiply(color, g.ramp(1.0, 0.77, film)))
    g.output(MP.MP_ROUGHNESS, g.mix(dry, g.ramp(0.11, 0.18, grain), film))
    g.output(MP.MP_SPECULAR, g.ramp(0.5, 0.255, film))


def terrain(g, scan):
    variation = macro_variation(g, scan)
    if scan:
        # StageMesh's terrain UV0 is world XY / 5 m, with matching tangents.
        g.micro_normal(scan, g.multiply(g.near(400.0, 3700.0), 0.30))
    up = g.channel(g.node(ue.MaterialExpressionPixelNormalWS), 'b')
    rock = g.ramp(0.42, 0.0, g.smooth(up, 0.52, 0.88))
    ground = g.mix(g.node(ue.MaterialExpressionVertexColor), g.color(0.20, 0.18, 0.145), rock)
    g.output(MP.MP_BASE_COLOR, g.multiply(ground, g.ramp(0.85, 1.13, variation)))
    g.output(MP.MP_ROUGHNESS, g.ramp(0.83, 0.96, variation))


def body_paint(g, scan):
    # Python does not expose the two UE 5.5 clear-coat custom-data slots. Use
    # a single glossy metallic finish, with flecks anchored to the moving shell.
    edge = g.node(ue.MaterialExpressionFresnel, exponent=5.0, base_reflect_fraction=0.04)
    color = g.multiply(g.tint(0.58, 0.024, 0.008), g.ramp(1.0, 0.85, edge))
    roughness = g.ramp(0.19, 0.105, edge)
    metallic = 0.39
    if scan:
        uv = g.node(ue.MaterialExpressionTextureCoordinate, u_tiling=1.75, v_tiling=1.75)
        flake = g.smooth(g.sample(scan, 'Roughness', uv), 0.70, 0.83)
        flecks = g.multiply(flake, g.near(85.0, 575.0))
        color = g.multiply(color, g.ramp(1.0, 1.065, flecks))
        roughness = g.multiply(roughness, g.ramp(1.0, 0.74, flecks))
        metallic = g.ramp(0.39, 0.80, flecks)
    g.output(MP.MP_BASE_COLOR, color)
    g.output(MP.MP_METALLIC, metallic)
    g.output(MP.MP_ROUGHNESS, roughness)
    g.output(MP.MP_SPECULAR, 0.5)


def build_graph(g, name, scan):
    if name in ('Asphalt', 'Concrete'):
        pavement(g, name, scan)
    elif name in ('RoadPaint', 'Curb'):
        road_paint(g, scan, name == 'Curb')
    elif name == 'Terrain':
        terrain(g, scan)
    elif name == 'Steel':
        g.output(MP.MP_BASE_COLOR, g.tint(0.48, 0.51, 0.55))
        g.output(MP.MP_METALLIC, 1.0)
        g.output(MP.MP_ROUGHNESS, 0.30)
    elif name == 'Paint':
        body_paint(g, scan)
    elif name == 'Catalog':
        # The runtime provides an sRGB BGRA8 texture and unmodified glTF UV0.
        # A neutral Engine default leaves Tint usable without a livery or scans.
        white = ASSETS.load_asset('/Engine/EngineResources/WhiteSquareTexture')
        if not isinstance(white, ue.Texture2D):
            raise RuntimeError('Missing Engine WhiteSquareTexture for the catalog material')
        livery = g.node(ue.MaterialExpressionTextureSampleParameter2D, parameter_name='Livery',
                        texture=white, sampler_type=ue.MaterialSamplerType.SAMPLERTYPE_COLOR,
                        const_coordinate=0)
        edge = g.node(ue.MaterialExpressionFresnel, exponent=5.0, base_reflect_fraction=0.04)
        g.output(MP.MP_BASE_COLOR, g.multiply(livery, g.tint(1.0, 1.0, 1.0)))
        g.output(MP.MP_ROUGHNESS, g.ramp(0.22, 0.12, edge))
        g.output(MP.MP_METALLIC, 0.24)
        g.output(MP.MP_SPECULAR, 0.50)
    elif name == 'Solid':
        g.output(MP.MP_BASE_COLOR, g.tint(0.78, 0.78, 0.78))
        g.output(MP.MP_ROUGHNESS, 0.54)
    elif name == 'Lamp':
        tint = g.tint(1.0, 0.88, 0.68)
        glow = g.node(ue.MaterialExpressionScalarParameter, parameter_name='Glow', default_value=3.0)
        g.output(MP.MP_BASE_COLOR, tint)
        g.output(MP.MP_EMISSIVE_COLOR, g.multiply(tint, glow))
        g.output(MP.MP_ROUGHNESS, 0.16)
    elif name == 'Glass':
        configure(g.material, blend_mode=ue.BlendMode.BLEND_TRANSLUCENT, two_sided=True,
                  translucency_lighting_mode=ue.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING)
        # More transmission looking straight through the windscreen; denser
        # tint at glancing angles. Avoid a screen-color/refraction pass.
        edge = g.node(ue.MaterialExpressionFresnel, exponent=5.0, base_reflect_fraction=0.04)
        tint = g.multiply(g.tint(0.035, 0.076, 0.098), g.ramp(1.0, 0.56, edge))
        g.output(MP.MP_BASE_COLOR, tint)
        g.output(MP.MP_SPECULAR, 0.52)
        g.output(MP.MP_ROUGHNESS, 0.052)
        g.output(MP.MP_OPACITY, g.ramp(0.12, 0.84, edge))
    else:
        raise ValueError(name)


def material(name, revision, scan):
    asset_name = f'M_{name}'
    path = f'{MATERIALS}/{asset_name}'
    asset = load_generated(path, ue.Material)
    # Kit tiers reuse filenames. A re-import can change a texture's resolution
    # (and therefore the baked macro mip), not just its pixels. Track every input.
    version = hashlib.sha256(revision)
    for channel, texture in sorted(scan.items()):
        version.update(f'{channel}:{ASSETS.get_metadata_tag(texture, STAMP)}'.encode())
    stamp = version.hexdigest()
    if asset:
        if ASSETS.get_metadata_tag(asset, STAMP) == stamp:
            return
        EDIT.delete_all_material_expressions(asset)
    else:
        asset = TOOLS.create_asset(asset_name, MATERIALS, ue.Material, ue.MaterialFactoryNew())
        if not asset:
            raise RuntimeError(f'Could not create {path}')
    configure(asset, used_with_instanced_static_meshes=True)
    build_graph(Graph(asset), name, scan)
    EDIT.layout_material_expressions(asset)
    EDIT.recompile_material(asset)
    save(asset, stamp)


def main():
    revision = (PROJECT / 'scripts' / 'prepare_editor.py').read_bytes()
    blank_map()
    asphalt = load_scan('Asphalt')
    concrete = load_scan('Concrete')

    def channels(*keys):
        return {key: asphalt[key] for key in keys} if asphalt else {}

    marking = channels('Color', 'Roughness')
    inputs = {
        'Asphalt': asphalt, 'Concrete': concrete, 'Terrain': channels('Color', 'NormalDX'),
        'Curb': marking, 'RoadPaint': marking, 'Paint': channels('Roughness'),
        'Steel': {}, 'Solid': {}, 'Lamp': {}, 'Glass': {}, 'Catalog': {},
    }
    for name, scan in inputs.items():
        material(name, revision, scan)
    ue.log('Apex Earth: startup map and eleven runtime materials ready.')


if __name__ == '__main__':
    main()
