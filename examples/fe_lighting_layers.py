#!/usr/bin/env python
#coding:utf-8
# Author: task/412
# Purpose: generate two alpha-height-driven lighting layers with distinct
#          light-source and material parameters:
#            1) feDiffuseLighting + overhead top fePointLight
#            2) feSpecularLighting + feSpotLight aimed at an in-plane point
#          The same named AlphaHeight input drives both chains, while every
#          parameter object stays independent per layer.
# License: MIT License

try:
    import svgwrite
except ImportError:
    # if svgwrite is not 'installed' append parent dir of __file__ to sys.path
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import xml.etree.ElementTree as ET

import svgwrite


WIDTH, HEIGHT = 800, 600
ALPHA_HEIGHT = "AlphaHeight"
SVG_NS = "http://www.w3.org/2000/svg"

dwg = svgwrite.Drawing("fe_lighting_layers.svg", size=(WIDTH, HEIGHT),
                       profile="full")

# ---------------------------------------------------------------------------
# Layer 1: diffuse reflection driven by the shared AlphaHeight input and an
# overhead TOP light (fePointLight directly above the plane centre).
# ---------------------------------------------------------------------------
diffuse_filter = dwg.defs.add(
    dwg.filter(id="DiffuseTopFilter", start=(0, 0), size=(WIDTH, HEIGHT),
               filterUnits="userSpaceOnUse"))
# Alpha-height source stage (the source alpha is the height map).
diffuse_filter.feGaussianBlur(in_="SourceAlpha", stdDeviation=2.5,
                              result=ALPHA_HEIGHT)
diffuse_lighting = diffuse_filter.feDiffuseLighting(
    in_=ALPHA_HEIGHT,
    result="DiffuseLit",
    surfaceScale=16,            # height scale of the alpha map
    diffuseConstant=1.2,        # kd: diffuse material constant (light amount)
    kernelUnitLength=1,
    lighting_color="#ffffff")
# top light: centred over the plane (400, 300) and high above it (+Z)
diffuse_lighting.fePointLight(source=(WIDTH / 2, HEIGHT / 2, 600))
# downstream reference: keep the lit result inside the alpha shape
diffuse_filter.feComposite("DiffuseLit", in2=ALPHA_HEIGHT,
                           operator="in", result="DiffuseLayer")

diffuse_group = dwg.add(dwg.g(id="layer-diffuse-top"))
diffuse_group.add(dwg.rect(insert=(0, 0), size=(WIDTH, HEIGHT),
                           fill="none",
                           filter="url(#DiffuseTopFilter)"))

# ---------------------------------------------------------------------------
# Layer 2: specular reflection driven by the SAME AlphaHeight input, with a
# SPOTLIGHT pointing at a point inside the plane (560, 420, 0).
# NOTE: the specularExponent on feSpotLight is the light-focus exponent;
#       the same-named attribute on feSpecularLighting is the material
#       shininess exponent. They are independent parameters with different
#       values and must not be shared.
# ---------------------------------------------------------------------------
specular_filter = dwg.defs.add(
    dwg.filter(id="SpecularSpotFilter", start=(0, 0), size=(WIDTH, HEIGHT),
               filterUnits="userSpaceOnUse"))
specular_filter.feGaussianBlur(in_="SourceAlpha", stdDeviation=2.5,
                               result=ALPHA_HEIGHT)
specular_lighting = specular_filter.feSpecularLighting(
    in_=ALPHA_HEIGHT,
    result="SpecularLit",
    surfaceScale=16,
    specularConstant=1.4,      # ks: specular material constant (light amount)
    specularExponent=36,      # material shininess exponent
    kernelUnitLength=1,
    lighting_color="#ffe9b0")
specular_lighting.feSpotLight(
    source=(110, 80, 320),
    target=(560, 420, 0),     # in-plane target (pointsAtZ defaults to 0)
    specularExponent=24,      # spotlight focus exponent (light parameter)
    limitingConeAngle=26)
specular_filter.feComposite("SpecularLit", in2=ALPHA_HEIGHT,
                             operator="in", result="SpecularLayer")

specular_group = dwg.add(dwg.g(id="layer-specular-spot"))
specular_group.add(dwg.rect(insert=(0, 0), size=(WIDTH, HEIGHT),
                            fill="none",
                            filter="url(#SpecularSpotFilter)"))

dwg.save()

# ---------------------------------------------------------------------------
# Read the generated XML back and report the per-light semantics.
# ---------------------------------------------------------------------------
root = ET.fromstring(dwg.tostring())
for filter_id, light_tag in (("DiffuseTopFilter", "fePointLight"),
                             ("SpecularSpotFilter", "feSpotLight")):
    filt = next(f for f in root.iter("{%s}filter" % SVG_NS)
                if f.get("id") == filter_id)
    lighting = next(c for c in list(filt)
                    if c.tag.endswith("feDiffuseLighting")
                    or c.tag.endswith("feSpecularLighting"))
    light = next(c for c in list(lighting)
                 if c.tag == "{%s}%s" % (SVG_NS, light_tag))
    print("%s: %s in=%r result=%r light=%s %s" % (
        filter_id, lighting.tag.split("}")[1], lighting.get("in"),
        lighting.get("result"), light_tag, dict(light.attrib)))

print("wrote fe_lighting_layers.svg")
