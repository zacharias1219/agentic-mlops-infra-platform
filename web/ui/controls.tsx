import { ButtonHTMLAttributes, InputHTMLAttributes } from "react";

type Variant = "primary" | "secondary" | "ghost";

export function Button({
  variant = "primary",
  type = "button",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return <button type={type} className={"button " + variant} {...props} />;
}

export function TextField(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input className="field" {...props} />;
}

export function Status({ value }: { value: string }) {
  return (
    <span className="status" data-state={value.toLowerCase()}>
      {value}
    </span>
  );
}
