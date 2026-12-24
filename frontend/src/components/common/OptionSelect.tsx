import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

export interface Option<T> {
  value: T;
  label: string;
}

interface OptionSelectProps<T> {
  value: T | undefined;
  options: Option<T>[];
  onChange: (value: T) => void;
  placeholder?: string;
  disabled?: boolean;
  className?: string;
  id?: string;
  "aria-label"?: string;
}

/** 下拉单选。底层组件只认非空字符串，所以按序号对应，选项的值可以是数字、布尔和空串 */
export function OptionSelect<T extends string | number | boolean>({
  value,
  options,
  onChange,
  placeholder,
  disabled,
  ...trigger
}: OptionSelectProps<T>) {
  const index = options.findIndex((option) => option.value === value);
  return (
    <Select
      value={index < 0 ? "" : String(index)}
      onValueChange={(next) => next && onChange(options[Number(next)].value)}
      disabled={disabled}
    >
      <SelectTrigger {...trigger}>
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent>
        {options.map((option, i) => (
          <SelectItem key={String(option.value)} value={String(i)}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

export const ENABLED_OPTIONS: Option<boolean>[] = [
  { value: true, label: "启用" },
  { value: false, label: "禁用" }
];
