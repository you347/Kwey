/*!
metal-fx@2.0.11 · Jakub Antalik · https://libraries.dev/metal

MIT License

Copyright (c) 2026 Jakub Antalik

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.


metal-fx
Copyright (c) Jakub Antalik

This product includes software developed by Paper Design, Inc.

  Paper Shaders (https://github.com/paper-design/shaders)
  Copyright (c) Paper Design, Inc.
  Licensed under the Apache License, Version 2.0
  http://www.apache.org/licenses/LICENSE-2.0

Specifically:

  * The `liquidMetal` fragment shader is consumed unmodified at build time
    from the `@paper-design/shaders` npm package and inlined into the
    distributed bundle. See src/engine/shaders.ts.

  * The sizing vertex shader in src/engine/shaders.ts (`VERT_SHADER_SRC`) is
    copied verbatim from `packages/shaders/src/vertex-shader.ts` @ 0.0.80.
    It is vendored rather than imported because the package exposes it only
    through `ShaderMount`, which owns its own canvas and animation loop.

No changes were made to either shader's source.


                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Derivative Works; within the Source form or
          documentation, if provided along with the Derivative Works; or,
          within a display generated by the Derivative Works, if and
          wherever such third-party notices normally appear. The contents
          of the NOTICE file are for informational purposes only and
          do not modify the License. You may add Your own attribution
          notices within Derivative Works that You distribute, alongside
          or as an addendum to the NOTICE text from the Work, provided
          that such additional attribution notices cannot be construed
          as modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS

   APPENDIX: How to apply the Apache License to your work.

      To apply the Apache License to your work, attach the following
      boilerplate notice, with the fields enclosed by brackets "[]"
      replaced with your own identifying information. (Don't include
      the brackets!)  The text should be enclosed in the appropriate
      comment syntax for the file format. We also recommend that a
      file or class name and description of purpose be included on the
      same "printed page" as the copyright notice for easier
      identification within third-party archives.

   Copyright [yyyy] [name of copyright owner]

   Licensed under the Apache License, Version 2.0 (the "License");
   you may not use this file except in compliance with the License.
   You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.
*/

// src/lib/motion-core/libraries-dev/demo-controls.jsx
import { useId } from "react";
import { jsx, jsxs } from "react/jsx-runtime";
function SegmentedChoice({ label, value, items, onChange, disabled = false }) {
  const name = useId();
  return /* @__PURE__ */ jsxs("fieldset", { className: "library-field", disabled, children: [
    /* @__PURE__ */ jsx("legend", { children: label }),
    /* @__PURE__ */ jsx("div", { className: "library-segments", children: items.map(([key, text]) => /* @__PURE__ */ jsxs("label", { children: [
      /* @__PURE__ */ jsx("input", { type: "radio", name, value: key, checked: key === value, onChange: () => onChange(key) }),
      /* @__PURE__ */ jsx("span", { children: text })
    ] }, key)) })
  ] });
}
function RangeControl({ label, value, min = 0, max = 100, step = 1, display = value, onChange, disabled = false }) {
  return /* @__PURE__ */ jsxs("label", { className: "library-field library-range", children: [
    /* @__PURE__ */ jsx("span", { children: label }),
    /* @__PURE__ */ jsxs("span", { className: "library-range-row", children: [
      /* @__PURE__ */ jsx("input", { "aria-label": label, type: "range", ...{ value, min, max, step, disabled }, onChange: (event) => onChange(event.target.valueAsNumber) }),
      /* @__PURE__ */ jsx("span", { className: "library-range-value", "aria-hidden": "true", children: display })
    ] })
  ] });
}

// src/lib/motion-core/libraries-dev/liquid-metal.jsx
import React, { memo, useMemo, useRef, useState as useState2 } from "react";
import { isMetalFxSupported, MetalBadge, MetalFx, MetalText, useMetalBend } from "metal-fx";

// src/lib/motion-core/libraries-dev/use-demo-option.js
import { useState } from "react";
function useDemoOption(option, fallback) {
  const [current, setCurrent] = useState({ option, value: option ?? fallback });
  const changed = !Object.is(option, current.option);
  const value = changed ? option ?? fallback : current.value;
  if (changed) setCurrent({ option, value });
  return [value, (next) => setCurrent({ option, value: next })];
}

// src/lib/motion-core/libraries-dev/liquid-metal.jsx
import { Fragment, jsx as jsx2, jsxs as jsxs2 } from "react/jsx-runtime";
var presets = {
  chromatic: ["Chromatic", "\u8679\u5F69"],
  silver: ["Silver", "\u94F6\u8272"],
  gold: ["Gold", "\u91D1\u8272"]
};
var BendRing = memo(function BendRing2({ target }) {
  useMetalBend(target);
  return null;
});
function LiquidMetalDemo({ reducedMotion, preview, locale, options = {} }) {
  const zh = locale === "zh";
  const { preset: initialPreset, variant: initialVariant, strength: initialStrength, paused: initialPaused, theme = "light" } = options;
  const [preset, setPreset] = useDemoOption(initialPreset, "chromatic");
  const [variant, setVariant] = useDemoOption(initialVariant, "circle");
  const [strength, setStrength] = useDemoOption(initialStrength, 1);
  const [paused, setPaused] = useDemoOption(initialPaused, false);
  const [armed, setArmed] = useState2(false);
  const ring = useRef(null);
  const panel = useRef(null);
  const reflection = useMemo(() => [{ ref: panel, strength: 0.3 }], []);
  const halted = reducedMotion || paused;
  const dark = theme === "dark";
  const circle = variant === "circle";
  const supported = useMemo(() => isMetalFxSupported(), []);
  const title = zh ? "\u4FE1\u53F7" : "Signal";
  const state = armed ? zh ? "\u5DF2\u542F\u52A8" : "Armed" : zh ? "\u5F85\u673A" : "Idle";
  const toggleLabel = armed ? zh ? "\u5173\u95ED\u4FE1\u53F7" : "Disarm signal" : zh ? "\u542F\u52A8\u4FE1\u53F7" : "Arm signal";
  const color = dark ? "#e0e1ec" : "#30333d";
  const surface = dark ? "#242734" : "#fff";
  const font = "650 38px/1.08 system-ui, sans-serif";
  return /* @__PURE__ */ jsxs2(Fragment, { children: [
    /* @__PURE__ */ jsx2("div", { className: "library-visual", style: { overflow: "clip" }, children: /* @__PURE__ */ jsxs2("div", { ref: panel, style: { width: "min(326px, 100%)", padding: "23px 20px 23px", borderRadius: 25, display: "grid", gap: 22, color, boxSizing: "border-box", background: dark ? "#252735" : "#f5f5f5" }, children: [
      /* @__PURE__ */ jsxs2("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, minHeight: 41 }, children: [
        halted ? /* @__PURE__ */ jsx2("span", { style: { font }, children: title }) : /* @__PURE__ */ jsx2(MetalText, { font, color, theme, strength, children: title }),
        /* @__PURE__ */ jsx2("div", { "aria-live": "polite", style: { lineHeight: 1 }, children: halted ? /* @__PURE__ */ jsx2("span", { style: { padding: "5px 9px", borderRadius: 999, background: dark ? "#404656" : "#d5dbe6", color, fontSize: 11 }, children: state }) : /* @__PURE__ */ jsx2(MetalBadge, { theme, strength, scale: 1.14, children: state }) })
      ] }),
      /* @__PURE__ */ jsxs2("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 16, minHeight: 58, paddingTop: 8 }, children: [
        /* @__PURE__ */ jsx2("div", { "aria-hidden": "true", style: { display: "flex", height: 32, alignItems: "center", gap: 3, minWidth: 44 }, children: [12, 20, 29, 17, 11].map((height, i) => /* @__PURE__ */ jsx2("span", { style: { display: "block", height: armed ? height : 5, width: 4, borderRadius: 4, background: armed ? dark ? "#8ad2b6" : "#24775c" : dark ? "#737c91" : "#7d8798", transition: reducedMotion ? "none" : "height .16s ease-out" } }, i)) }),
        /* @__PURE__ */ jsx2(MetalFx, { ref: ring, preset, variant, theme, paused: halted, strength, normalizeHostStyles: false, reflectionTargets: reflection, innerShadow: true, ringCssPx: circle ? 2.5 : 2, style: { backgroundColor: surface }, children: /* @__PURE__ */ jsx2(
          "button",
          {
            type: "button",
            "aria-label": toggleLabel,
            "aria-pressed": armed,
            onClick: () => setArmed(!armed),
            style: { minWidth: circle ? 54 : 110, minHeight: 48, height: circle ? 54 : 48, padding: circle ? 0 : "0 13px", borderRadius: 30, border: supported ? 0 : `1px solid ${dark ? "#52586b" : "#a7afc1"}`, background: supported ? "transparent" : surface, color, font: "650 13px/1 system-ui, sans-serif", cursor: "pointer" },
            children: circle ? /* @__PURE__ */ jsx2("span", { "aria-hidden": "true", style: { display: "inline-block", width: 11, height: 11, borderRadius: "50%", border: `2px solid ${armed ? dark ? "#8ad2b6" : "#24775c" : dark ? "#ced2e0" : "#758098"}`, background: armed ? dark ? "#8ad2b6" : "#24775c" : "transparent" } }) : toggleLabel
          }
        ) }),
        supported && circle && !halted && !preview && /* @__PURE__ */ jsx2(BendRing, { target: ring })
      ] })
    ] }) }),
    /* @__PURE__ */ jsxs2("div", { className: "library-controls", children: [
      /* @__PURE__ */ jsx2(SegmentedChoice, { label: zh ? "\u91D1\u5C5E\u6750\u8D28" : "Finish", value: preset, onChange: setPreset, items: Object.entries(presets).map(([key, labels]) => [key, labels[Number(zh)]]) }),
      /* @__PURE__ */ jsx2(SegmentedChoice, { label: zh ? "\u5F62\u72B6" : "Shape", value: variant, onChange: setVariant, items: [["circle", zh ? "\u5706\u5F62" : "Circle"], ["button", zh ? "\u80F6\u56CA" : "Pill"]] }),
      /* @__PURE__ */ jsx2(RangeControl, { label: zh ? "\u53CD\u5149\u5F3A\u5EA6" : "Intensity", min: 0, max: 1, step: 0.05, value: strength, display: Math.round(strength * 100) + "%", onChange: setStrength }),
      /* @__PURE__ */ jsx2("button", { type: "button", "aria-pressed": paused, onClick: () => setPaused(!paused), children: paused ? zh ? "\u6062\u590D\u52A8\u6548" : "Resume motion" : zh ? "\u6682\u505C\u52A8\u6548" : "Pause motion" })
    ] })
  ] });
}

// src/lib/motion-core/libraries-dev/mount.jsx
import { useEffect } from "react";
import { createRoot } from "react-dom/client";
import { createSurface } from "./motion-runtime";
import { jsx as jsx3 } from "react/jsx-runtime";
var stylesBySlug = {
  "liquid-metal": ["metal-fx-styles", "mfx-bare-style", "mfx-bend-style"]
};
function Demo({ Scene, options, reducedMotion, preview, onReady }) {
  const locale = options.locale ?? "en";
  useEffect(() => {
    onReady?.();
  }, [onReady]);
  return /* @__PURE__ */ jsx3(
    "div",
    {
      className: "library-demo",
      lang: locale,
      "data-preview": preview,
      "data-controls": options.showControls !== false,
      "data-reduced": reducedMotion,
      children: /* @__PURE__ */ jsx3(Scene, { options, reducedMotion, preview, locale })
    }
  );
}
function mountLibraryDemo(target, initialOptions, scene2, settings = {}) {
  const { Scene, slug, width, height, css } = scene2;
  const { preview = false, onReady } = settings;
  let options = { ...initialOptions };
  let destroyed = false;
  const scope = createSurface(target, { markup: "", css, width, height, responsive: true }, options);
  const reactRoot = createRoot(scope.body);
  const document = target.ownerDocument;
  const media = document.defaultView.matchMedia("(prefers-reduced-motion: reduce)");
  const draw = () => reactRoot.render(
    /* @__PURE__ */ jsx3(Demo, { Scene, options, reducedMotion: scope.reduced() || document.hidden, preview, onReady })
  );
  const styleIds = stylesBySlug[slug];
  if (styleIds) {
    const mirror = () => {
      for (const id of styleIds) {
        const source = document.getElementById(id);
        if (source && !scope.root.getElementById(id)) scope.root.append(source.cloneNode(true));
      }
    };
    const observer = new document.defaultView.MutationObserver(mirror);
    observer.observe(document.head, { childList: true });
    scope.addCleanup(() => observer.disconnect());
    mirror();
  }
  scope.on(media, "change", draw);
  scope.on(document, "visibilitychange", draw);
  draw();
  return {
    ...scope.controller,
    update(next) {
      if (destroyed) return;
      options = { ...options, ...next };
      scope.controller.update(next);
      draw();
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      scope.controller.destroy();
      queueMicrotask(() => reactRoot.unmount());
    }
  };
}

// src/lib/motion-core/libraries-dev/liquid-metal-entry.js
var scene = { slug: "liquid-metal", width: 820, height: 440, css: ".library-demo {\n  display: flex;\n  flex-direction: column;\n  justify-content: center;\n  align-items: center;\n  gap: 18px;\n  padding: 20px 16px;\n  min-height: var(--motion-height);\n  background: #fff;\n  color: #111;\n  color-scheme: light;\n  font: 14px/1.4 system-ui, sans-serif;\n}\n\n.library-visual {\n  display: grid;\n  place-items: center;\n  width: 100%;\n  min-width: 0;\n  flex: 1;\n}\n\n.library-demo[data-preview=true] .library-controls,\n.library-demo[data-controls=false] .library-controls {\n  display: none;\n}\n\n.library-controls {\n  display: flex;\n  flex-wrap: wrap;\n  justify-content: flex-start;\n  align-items: end;\n  gap: 12px 18px;\n  width: min(100%, 560px);\n  margin: 0;\n  padding-top: 12px;\n  border-top: 1px solid #ededed;\n}\n\n.library-field {\n  display: grid;\n  min-width: 0;\n  max-width: 100%;\n  gap: 5px;\n  padding: 0;\n  margin: 0;\n  border: 0;\n  color: #646464;\n  font: 500 12px/1.35 system-ui, sans-serif;\n}\n\n.library-field legend { margin-bottom: 5px; padding: 0; }\n.library-segments {\n  display: flex;\n  flex-wrap: wrap;\n  gap: 3px;\n}\n.library-segments label { position: relative; display: grid; cursor: pointer; }\n.library-segments input { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; margin: 0; cursor: inherit; }\n.library-segments span,\n.library-controls > button,\n.library-select-trigger {\n  display: inline-flex;\n  align-items: center;\n  justify-content: center;\n  min-height: 32px;\n  max-width: 100%;\n  padding: 4px 8px;\n  border: 0;\n  border-radius: 6px;\n  background: #f4f4f4;\n  color: #111;\n  font: 500 13px/1.35 system-ui, sans-serif;\n}\n.library-segments input:checked + span,\n.library-controls > button[aria-pressed=true] { background: #111; color: #fff; }\n.library-segments input:disabled + span { opacity: .55; }\n.library-segments label:has(:disabled) { cursor: default; }\n.library-controls > button, .library-select-trigger { cursor: pointer; }\n.library-controls :is(button, input):disabled { cursor: default; }\n.library-controls > button:disabled, .library-select-trigger:disabled { opacity: .55; }\n.library-select-trigger {\n  justify-content: space-between;\n  gap: 10px;\n  min-width: 88px;\n  background: #fff;\n  box-shadow: inset 0 0 0 1px #e5e5e5;\n}\n.library-select-trigger svg, .library-select-item svg { display: block; }\n.library-select-positioner { z-index: 8; }\n.library-select-popup {\n  min-width: var(--anchor-width);\n  max-height: min(248px, var(--available-height));\n  overflow-y: auto;\n  overscroll-behavior: contain;\n  outline: none;\n  padding: 4px;\n  border-radius: 9px;\n  background: #fff;\n  box-shadow: 0 4px 16px #0002;\n  color: #111;\n  font: 500 13px/1.35 system-ui, sans-serif;\n}\n.library-select-item {\n  display: flex;\n  justify-content: space-between;\n  align-items: center;\n  gap: 12px;\n  min-height: 32px;\n  padding: 4px 8px;\n  border-radius: 5px;\n  cursor: pointer;\n  outline: none;\n}\n.library-select-item[data-highlighted], .library-select-trigger[data-popup-open] { background: #f4f4f4; }\n.library-range-row { display: flex; align-items: center; gap: 6px; }\n.library-range-value { min-width: 3ch; color: #111; font-variant-numeric: tabular-nums; }\n.library-controls input[type=range] { width: 86px; min-height: 32px; margin: 0; accent-color: #111; }\n.library-demo :is(button, input):focus-visible,\n.library-segments input:focus-visible + span {\n  outline: 2px solid #2563eb;\n  outline-offset: 2px;\n}\n.library-demo[data-reduced=true] :is(.library-visual, .library-visual *) {\n  animation-play-state: paused !important;\n  transition-duration: 0s !important;\n}\n\n@media (max-width: 360px) {\n  .library-demo { padding: 12px; gap: 12px; }\n  .library-controls { gap: 8px 12px; }\n}\n", Scene: LiquidMetalDemo };
function mountLiquidMetal(target, options = {}) {
  return mountLibraryDemo(target, options, scene);
}
export {
  mountLiquidMetal
};
