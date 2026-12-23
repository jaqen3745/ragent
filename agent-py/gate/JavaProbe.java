import cn.dev33.satoken.SaManager;
import cn.dev33.satoken.config.SaTokenConfig;
import cn.dev33.satoken.dao.SaTokenDaoForRedisTemplate;
import cn.dev33.satoken.json.SaJsonTemplateForJackson3;
import cn.dev33.satoken.stp.StpUtil;
import cn.hutool.core.lang.Snowflake;
import org.springframework.core.io.FileSystemResource;
import org.springframework.data.redis.connection.RedisStandaloneConfiguration;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;

import java.util.Collections;
import java.util.List;

/**
 * 用 Java 端真实的库写登录态、领机器号、生成 ID，供 Python 侧核对。
 * 用法：java -cp 类路径 JavaProbe.java 端口 密码 lua脚本路径 用户ID
 */
public class JavaProbe {

    @SuppressWarnings({"rawtypes", "unchecked"})
    public static void main(String[] args) {
        RedisStandaloneConfiguration redis = new RedisStandaloneConfiguration("127.0.0.1", Integer.parseInt(args[0]));
        redis.setPassword(args[1]);
        LettuceConnectionFactory factory = new LettuceConnectionFactory(redis);
        factory.afterPropertiesSet();
        factory.start();
        try {
            // 与 application.yaml 的 sa-token 段一致
            SaManager.setConfig(new SaTokenConfig().setTokenName("Authorization").setTimeout(2592000)
                    .setIsConcurrent(true).setIsShare(false).setTokenStyle("simple-uuid")
                    .setIsLog(false).setIsPrint(false));
            // 线上由 sa-token-spring-boot4-starter 自动挂上
            SaManager.setSaJsonTemplate(new SaJsonTemplateForJackson3());
            SaTokenDaoForRedisTemplate dao = new SaTokenDaoForRedisTemplate();
            dao.init(factory);
            SaManager.setSaTokenDao(dao);

            String userId = args[3];
            System.out.println("valid=" + StpUtil.createLoginSession(userId));
            String kicked = StpUtil.createLoginSession(userId);
            StpUtil.kickoutByTokenValue(kicked);
            System.out.println("kicked=" + kicked);
            String loggedOut = StpUtil.createLoginSession(userId);
            StpUtil.logoutByTokenValue(loggedOut);
            System.out.println("loggedOut=" + loggedOut);
            System.out.println("unknownUser=" + StpUtil.createLoginSession("1"));

            // 与 SnowflakeIdInitializer 相同的领号方式
            DefaultRedisScript<List> script = new DefaultRedisScript<>();
            script.setLocation(new FileSystemResource(args[2]));
            script.setResultType(List.class);
            StringRedisTemplate template = new StringRedisTemplate(factory);
            List<Long> machine = template.execute(script, Collections.emptyList());
            Snowflake snowflake = new Snowflake(machine.get(0), machine.get(1));
            long id = snowflake.nextId();
            System.out.println("snowflake=" + id + "," + snowflake.getWorkerId(id) + ","
                    + snowflake.getDataCenterId(id) + "," + snowflake.getGenerateDateTime(id));
        } finally {
            factory.destroy();
        }
    }
}
