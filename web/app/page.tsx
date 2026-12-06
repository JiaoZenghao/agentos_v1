import { loginConfig } from "../lib/config";
import { Workstation } from "../components/workstation";
export const dynamic = "force-dynamic";
export default function Page() {
  return <Workstation config={loginConfig()} />;
}
