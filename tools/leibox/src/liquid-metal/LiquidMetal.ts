import { mountLiquidMetal, type LiquidMetalOptions } from "./LiquidMetalEngine.js";
import type { MotionController } from "./motion-runtime";

/** Mount into any DOM node. Call update() for options and destroy() on removal. */
export function mount(target: HTMLElement, options: LiquidMetalOptions = {}): ReturnType<typeof mountLiquidMetal> {
  return mountLiquidMetal(target, options);
}
export type { LiquidMetalOptions };
