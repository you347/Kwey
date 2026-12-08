import type { MotionOptions, MotionController } from "./motion-runtime";
export type LiquidMetalOptions = MotionOptions & { locale?: "en" | "zh"; showControls?: boolean; preset?: "chromatic" | "silver" | "gold"; variant?: "circle" | "button"; strength?: number; paused?: boolean; theme?: "dark" | "light" };
export function mountLiquidMetal(target: HTMLElement, options?: LiquidMetalOptions): Omit<MotionController, "update"> & { update(options: LiquidMetalOptions): void };
