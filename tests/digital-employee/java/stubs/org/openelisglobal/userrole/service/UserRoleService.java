package org.openelisglobal.userrole.service;
import java.util.List;
import org.openelisglobal.userrole.valueholder.UserLabUnitRoles;
public interface UserRoleService {
    List<String> getRoleIdsForUser(String userId);
    UserLabUnitRoles getUserLabUnitRoles(String userId);
}
