import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";

const button = cva("button", {
  variants: {
    variant: { primary: "primary", secondary: "secondary", ghost: "ghost" },
  },
  defaultVariants: { variant: "primary" },
});
export function Button({
  asChild,
  variant,
  className,
  ...props
}: ComponentProps<"button"> &
  VariantProps<typeof button> & { asChild?: boolean }) {
  const Tag = asChild ? Slot : "button";
  return <Tag className={button({ variant, className })} {...props} />;
}
