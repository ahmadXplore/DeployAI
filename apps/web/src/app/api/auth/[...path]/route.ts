import { NextRequest, NextResponse } from "next/server";

import { getNeonAuth, isManagedAuthEnabled } from "@/lib/auth/server";

type AuthRouteContext = { params: Promise<{ path: string[] }> };

function disabledResponse() {
  return NextResponse.json(
    { error: "Managed authentication is disabled in local mode." },
    { status: 503 },
  );
}

export async function GET(request: NextRequest, context: AuthRouteContext) {
  if (!isManagedAuthEnabled()) return disabledResponse();
  return getNeonAuth().handler().GET(request, context);
}

export async function POST(request: NextRequest, context: AuthRouteContext) {
  if (!isManagedAuthEnabled()) return disabledResponse();
  return getNeonAuth().handler().POST(request, context);
}

export async function PUT(request: NextRequest, context: AuthRouteContext) {
  if (!isManagedAuthEnabled()) return disabledResponse();
  return getNeonAuth().handler().PUT(request, context);
}

export async function PATCH(request: NextRequest, context: AuthRouteContext) {
  if (!isManagedAuthEnabled()) return disabledResponse();
  return getNeonAuth().handler().PATCH(request, context);
}

export async function DELETE(request: NextRequest, context: AuthRouteContext) {
  if (!isManagedAuthEnabled()) return disabledResponse();
  return getNeonAuth().handler().DELETE(request, context);
}
