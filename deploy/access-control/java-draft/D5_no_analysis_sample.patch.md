# D5 Java patch 草案（**未編譯、未測試、未上線**；官方映像不含此改動，驗收不依賴它）

目標：無 analysis 的樣本（剛接收、尚未開測項）只有「建立者＋Reception」可見，取代現行「人人可見」。
現況【已查證 `src/main/java/org/openelisglobal/sample/service/SampleLabUnitScopeServiceImpl.java:101-103`】：`belongsToSections()` 在 `analyses.isEmpty()` 時回 `true`。

```diff
--- a/src/main/java/org/openelisglobal/sample/service/SampleLabUnitScopeServiceImpl.java
+++ b/src/main/java/org/openelisglobal/sample/service/SampleLabUnitScopeServiceImpl.java
@@ isVisible(String sysUserId, Sample sample)
         if (sysUserId.equals(sample.getSysUserId())) {
             return true;
         }
-        return belongsToSections(sample, allowed);
+        if (!hasAnyAnalysis(sample)) {   // D5: nobody else may see a sample that has no analysis yet
+            return userRoleService.userInRole(sysUserId, Constants.ROLE_RECEPTION);
+        }
+        return belongsToSections(sample, allowed);
     }
@@
+    private boolean hasAnyAnalysis(Sample sample) {
+        List<Analysis> a = analysisService.getAnalysesBySampleId(sample.getId());
+        if (a != null && !a.isEmpty()) return true;
+        return vectorPoolService.getBySampleId(sample.getId()).stream()
+                .anyMatch(p -> !analysisService.getAnalysesByVectorPoolId(String.valueOf(p.getId())).isEmpty());
+    }
```
單元測試（待補，`SampleLabUnitScopeServiceImplTest`）：①無 analysis＋非建立者＋非 Reception → false；②建立者 → true；③Reception → true；④有 analysis 者行為不變。
為什麼不上線：官方映像 `itechuw/openelis-global-2:develop` 不會包含此改動，需自行 build 映像；本次不做。gateway 版（只對帶 ID 的直接存取生效）見 README_zh.md §7。
