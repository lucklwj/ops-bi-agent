import { Suspense } from "react";
import Loading from "@/app/loading";
import WorkbenchPage from "@/features/workbench/workbench-page";

export default function Page() {
  return (
    <Suspense fallback={<Loading />}>
      <WorkbenchPage />
    </Suspense>
  );
}
