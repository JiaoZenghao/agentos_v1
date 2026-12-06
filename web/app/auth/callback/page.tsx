import { loginConfig } from "../../../lib/config";
import { Callback } from "./callback";
export const dynamic = "force-dynamic";
export default function Page() {
  return <Callback config={loginConfig()} />;
}
