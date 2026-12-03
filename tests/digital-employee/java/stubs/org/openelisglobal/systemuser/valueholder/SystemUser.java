package org.openelisglobal.systemuser.valueholder;
public class SystemUser {
    private String id, loginName, firstName, lastName, isActive;
    public SystemUser(String id, String loginName, String firstName, String lastName, String isActive) {
        this.id = id; this.loginName = loginName; this.firstName = firstName; this.lastName = lastName; this.isActive = isActive;
    }
    public String getId() { return id; }
    public String getLoginName() { return loginName; }
    public String getFirstName() { return firstName; }
    public String getLastName() { return lastName; }
    public String getIsActive() { return isActive; }
}
