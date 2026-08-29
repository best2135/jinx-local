import { startMove } from "../_start";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  return startMove(request, "move/resume");
}
