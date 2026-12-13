import { NextRequest, NextResponse } from "next/server";

import { getNeonAuth, isManagedAuthEnabled } from "@/lib/auth/server";

export async function proxy(request: NextRequest) {
  if (!isManagedAuthEnabled()) return NextResponse.next();
  return getNeonAuth().middleware({
    loginUrl: "/auth",
    publicRoutes: ["/auth"],
  })(request);
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
